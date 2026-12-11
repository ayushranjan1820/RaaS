"""
Corpus manifest and golden-set loading, plus a lint that keeps the golden set honest.

Relevance is judged by evidence, not by chunk id: a retrieved passage supports a gold item when
it comes from the gold document and contains the gold evidence string (after `normalize`). That
keeps labels valid when the chunker changes, and the lint proves every evidence string exists.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from raas_core.textproc import normalize

EVALS_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CORPUS = EVALS_ROOT / "corpus" / "acme-cloud"
DEFAULT_GOLDEN = EVALS_ROOT / "golden" / "retrieval.jsonl"

CLASSIFICATIONS = ("public", "nda", "internal", "restricted")
KINDS = ("soc2_report", "policy", "certificate", "architecture", "procedure", "other")


@dataclass(frozen=True, slots=True)
class CorpusDocument:
    slug: str
    file: str
    title: str
    kind: str
    classification: str
    groups: tuple[str, ...]
    valid_until: date | None = None


@dataclass(frozen=True, slots=True)
class Corpus:
    root: Path
    tenant_name: str
    tenant_slug: str
    disclosable_groups: tuple[str, ...]
    as_of: date
    documents: tuple[CorpusDocument, ...]

    def document(self, slug: str) -> CorpusDocument:
        for doc in self.documents:
            if doc.slug == slug:
                return doc
        raise KeyError(slug)

    def read(self, doc: CorpusDocument) -> bytes:
        return (self.root / doc.file).read_bytes()


@dataclass(frozen=True, slots=True)
class Gold:
    doc: str
    evidence: str


@dataclass(frozen=True, slots=True)
class GoldenQuestion:
    id: str
    topic: str
    question: str
    gold: tuple[Gold, ...]
    # "curator" (sees everything), "member:<g1>,<g2>" (a non-curator user's groups) or
    # "external:<level>" (a questionnaire run: disclosable groups, level cap, no expired sources).
    scope: str = "curator"
    # Documents that must never appear for this scope (access probes).
    forbidden: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_probe(self) -> bool:
        return bool(self.forbidden)


def load_corpus(root: Path = DEFAULT_CORPUS) -> Corpus:
    raw = tomllib.loads((root / "manifest.toml").read_text(encoding="utf-8"))
    tenant = raw["tenant"]
    docs = tuple(
        CorpusDocument(
            slug=d["slug"],
            file=d["file"],
            title=d["title"],
            kind=d["kind"],
            classification=d["classification"],
            groups=tuple(d["groups"]),
            valid_until=date.fromisoformat(d["valid_until"]) if "valid_until" in d else None,
        )
        for d in raw["documents"]
    )
    return Corpus(
        root=root,
        tenant_name=tenant["name"],
        tenant_slug=tenant["slug"],
        disclosable_groups=tuple(tenant["disclosable_groups"]),
        as_of=date.fromisoformat(tenant["as_of"]),
        documents=docs,
    )


def load_golden(path: Path = DEFAULT_GOLDEN) -> list[GoldenQuestion]:
    questions: list[GoldenQuestion] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}:{line_no}: invalid JSON: {exc}") from exc
        questions.append(
            GoldenQuestion(
                id=row["id"],
                topic=row["topic"],
                question=row["question"],
                gold=tuple(Gold(g["doc"], g["evidence"]) for g in row.get("gold", [])),
                scope=row.get("scope", "curator"),
                forbidden=tuple(row.get("forbidden", [])),
            )
        )
    return questions


def supports(text: str, evidence: str) -> bool:
    return normalize(evidence) in normalize(text)


def _valid_scope(scope: str) -> bool:
    if scope == "curator":
        return True
    kind, _, arg = scope.partition(":")
    if kind == "member":
        return bool(arg) and all(g.strip() for g in arg.split(","))
    return kind == "external" and arg in CLASSIFICATIONS


def lint(corpus: Corpus, questions: list[GoldenQuestion]) -> list[str]:
    """Problems that would make metrics meaningless; an empty list means the set is usable."""
    problems: list[str] = []
    slugs = [d.slug for d in corpus.documents]
    if len(set(slugs)) != len(slugs):
        problems.append("manifest: duplicate document slugs")
    for doc in corpus.documents:
        if doc.classification not in CLASSIFICATIONS:
            problems.append(f"manifest {doc.slug}: unknown classification {doc.classification!r}")
        if doc.kind not in KINDS:
            problems.append(f"manifest {doc.slug}: unknown kind {doc.kind!r}")
        if not doc.groups:
            problems.append(f"manifest {doc.slug}: no access groups")
        if not (corpus.root / doc.file).is_file():
            problems.append(f"manifest {doc.slug}: missing file {doc.file}")
    texts = {
        d.slug: (corpus.root / d.file).read_text(encoding="utf-8")
        for d in corpus.documents
        if (corpus.root / d.file).is_file()
    }
    seen: set[str] = set()
    for q in questions:
        if q.id in seen:
            problems.append(f"{q.id}: duplicate id")
        seen.add(q.id)
        if not q.question.strip():
            problems.append(f"{q.id}: empty question")
        if not _valid_scope(q.scope):
            problems.append(f"{q.id}: invalid scope {q.scope!r}")
        if not q.gold and not q.forbidden:
            problems.append(f"{q.id}: needs gold evidence or forbidden documents")
        for slug in q.forbidden:
            if slug not in texts:
                problems.append(f"{q.id}: forbidden document {slug!r} is not in the corpus")
        for g in q.gold:
            if g.doc not in texts:
                problems.append(f"{q.id}: gold document {g.doc!r} is not in the corpus")
            elif not supports(texts[g.doc], g.evidence):
                problems.append(f"{q.id}: evidence {g.evidence!r} not found in {g.doc}")
            if g.doc in q.forbidden:
                problems.append(f"{q.id}: {g.doc!r} is both gold and forbidden")
    return problems
