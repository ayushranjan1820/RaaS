"""
Retrieval evaluation: ingest the corpus through the real worker pipeline, run every golden
question through `RetrievalService` under its access scope, and score the rankings.

Everything between the question and the ranked passages is production code: the parser and
chunker, the embedder, Qdrant hybrid search with RRF, the Postgres re-check and the reranker.
Only the corpus loader and the scoring live here.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select

from raas_core import db, storage
from raas_core.models import DEFAULT_TENANT_SETTINGS, Document, DocumentAcl, Group, Tenant
from raas_core.retrieval.citations import find_quote
from raas_core.retrieval.service import AccessScope, RetrievalService, RetrievedChunk
from raas_core.tenancy import Classification
from raas_evals.golden import Corpus, GoldenQuestion, supports
from raas_evals.metrics import KS, first_relevant, summarize
from raas_worker.ingest.pipeline import IngestDeps, delete_document, process_document

EVAL_NAMESPACE = uuid.UUID("3d0f4f5e-8a57-4c39-9d7e-5b1f0e2a6c44")
MIME = {".md": "text/markdown", ".txt": "text/plain"}


def tenant_id_for(corpus: Corpus) -> uuid.UUID:
    return uuid.uuid5(EVAL_NAMESPACE, f"tenant:{corpus.tenant_slug}")


def document_id_for(corpus: Corpus, slug: str) -> uuid.UUID:
    return uuid.uuid5(EVAL_NAMESPACE, f"{corpus.tenant_slug}:document:{slug}")


async def index_corpus(corpus: Corpus, deps: IngestDeps) -> dict[uuid.UUID, str]:
    """(Re)create the evaluation tenant's documents and ingest them; returns id → slug."""
    tenant_id = tenant_id_for(corpus)
    settings = {**DEFAULT_TENANT_SETTINGS, "disclosable_groups": list(corpus.disclosable_groups)}
    async with db.tenant_session(tenant_id) as session, session.begin():
        tenant = await session.get(Tenant, tenant_id)
        if tenant is None:
            session.add(
                Tenant(
                    id=tenant_id,
                    slug=corpus.tenant_slug,
                    name=corpus.tenant_name,
                    plan="internal",
                    settings=settings,
                )
            )
        else:
            tenant.settings = settings
        await session.flush()
        wanted = {g for d in corpus.documents for g in d.groups} | set(corpus.disclosable_groups)
        existing = set((await session.execute(select(Group.name))).scalars())
        session.add_all(
            Group(
                id=uuid.uuid5(EVAL_NAMESPACE, f"{tenant_id}:group:{name}"),
                tenant_id=tenant_id,
                name=name,
            )
            for name in sorted(wanted - existing)
        )
        stale = list((await session.execute(select(Document.id))).scalars())
    for doc_id in stale:
        await delete_document(deps.store, deps.vectors, tenant_id, doc_id)

    slugs: dict[uuid.UUID, str] = {}
    for doc in corpus.documents:
        data = corpus.read(doc)
        doc_id = document_id_for(corpus, doc.slug)
        suffix = doc.file[doc.file.rfind(".") :].lower()
        mime = MIME.get(suffix, "application/octet-stream")
        key = storage.document_key(tenant_id, doc_id, 1, "original")
        stored = await deps.store.put(key, data, content_type=mime)
        async with db.tenant_session(tenant_id) as session, session.begin():
            session.add(
                Document(
                    id=doc_id,
                    tenant_id=tenant_id,
                    title=doc.title,
                    kind=doc.kind,
                    filename=doc.file,
                    mime=mime,
                    size_bytes=stored.size,
                    sha256=stored.sha256,
                    blob_key=key,
                    classification=int(Classification.parse(doc.classification)),
                    valid_until=doc.valid_until,
                )
            )
            await session.flush()
            session.add_all(
                DocumentAcl(tenant_id=tenant_id, document_id=doc_id, group_name=g)
                for g in doc.groups
            )
        status = await process_document(deps, tenant_id, doc_id)
        if status != "indexed":
            raise RuntimeError(f"{doc.slug}: ingestion ended in status {status!r}")
        slugs[doc_id] = doc.slug
    return slugs


def scope_for(question: GoldenQuestion, corpus: Corpus) -> AccessScope:
    tenant_id = tenant_id_for(corpus)
    kind, _, arg = question.scope.partition(":")
    if kind == "curator":
        return AccessScope.for_viewer(tenant_id, curator=True, member_groups=[])
    if kind == "member":
        groups = [g.strip() for g in arg.split(",") if g.strip()]
        return AccessScope.for_viewer(tenant_id, curator=False, member_groups=groups)
    if kind == "external":
        return AccessScope.for_disclosure(
            tenant_id,
            disclosure_level=int(Classification.parse(arg)),
            disclosable_groups=corpus.disclosable_groups,
        )
    raise ValueError(f"{question.id}: unknown scope {question.scope!r}")


@dataclass(slots=True)
class Hit:
    doc: str
    ordinal: int
    heading: str
    score: float
    relevant: bool


@dataclass(slots=True)
class QuestionResult:
    id: str
    topic: str
    scope: str
    question: str
    graded: bool
    rank: int | None
    quote_found: bool | None
    leaks: list[str]
    hits: list[Hit]


@dataclass(slots=True)
class EvalReport:
    config: dict[str, Any]
    overall: dict[str, float]
    by_topic: dict[str, dict[str, float]]
    probes: dict[str, Any]
    questions: list[QuestionResult] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def _judge(
    question: GoldenQuestion, chunks: list[RetrievedChunk], slugs: dict[uuid.UUID, str]
) -> QuestionResult:
    hits: list[Hit] = []
    quote_found: bool | None = None
    for chunk in chunks:
        slug = slugs.get(chunk.document_id, "?")
        matching = [g for g in question.gold if g.doc == slug and supports(chunk.text, g.evidence)]
        if matching and quote_found is None:
            # The deterministic citation verifier must locate the evidence in the stored passage.
            quote_found = any(find_quote(g.evidence, chunk.text)[2] for g in matching)
        hits.append(
            Hit(
                doc=slug,
                ordinal=chunk.ordinal,
                heading=" > ".join(chunk.heading_path),
                score=round(
                    chunk.rerank_score if chunk.rerank_score is not None else chunk.score, 5
                ),
                relevant=bool(matching),
            )
        )
    leaks = sorted({h.doc for h in hits if h.doc in question.forbidden})
    return QuestionResult(
        id=question.id,
        topic=question.topic,
        scope=question.scope,
        question=question.question,
        graded=bool(question.gold),
        rank=first_relevant([h.relevant for h in hits]) if question.gold else None,
        quote_found=quote_found,
        leaks=leaks,
        hits=hits,
    )


async def evaluate(
    corpus: Corpus,
    questions: list[GoldenQuestion],
    service: RetrievalService,
    slugs: dict[uuid.UUID, str],
    *,
    k: int = max(KS),
    config: dict[str, Any] | None = None,
) -> EvalReport:
    results: list[QuestionResult] = []
    started = time.perf_counter()
    async with db.tenant_session(tenant_id_for(corpus)) as session:
        for q in questions:
            found = await service.search(
                session, scope_for(q, corpus), q.question, limit=k, today=corpus.as_of
            )
            results.append(_judge(q, found.chunks, slugs))
    elapsed = time.perf_counter() - started

    graded = [r for r in results if r.graded]
    overall = summarize([r.rank for r in graded])
    quoted = [r.quote_found for r in graded if r.quote_found is not None]
    overall["quote_found"] = round(sum(quoted) / len(quoted), 4) if quoted else 0.0
    by_topic_ranks: dict[str, list[int | None]] = defaultdict(list)
    for r in graded:
        by_topic_ranks[r.topic].append(r.rank)
    by_topic = {
        topic: {"n": float(len(ranks)), **summarize(ranks)}
        for topic, ranks in sorted(by_topic_ranks.items())
    }
    probes = [r for r, q in zip(results, questions, strict=True) if q.is_probe]
    leaked = [r for r in probes if r.leaks]
    return EvalReport(
        config={
            **(config or {}),
            "k": k,
            "questions": len(questions),
            "graded": len(graded),
            "as_of": corpus.as_of.isoformat(),
            "seconds": round(elapsed, 2),
            "ms_per_query": round(1000 * elapsed / max(len(questions), 1), 1),
        },
        overall=overall,
        by_topic=by_topic,
        probes={
            "count": len(probes),
            "leaks": sum(len(r.leaks) for r in leaked),
            "leaked": {r.id: r.leaks for r in leaked},
        },
        questions=results,
    )


def check(report: EvalReport, thresholds: dict[str, float]) -> list[str]:
    """Threshold failures (empty when the run passes). `leaks` is a maximum, the rest minimums."""
    failures: list[str] = []
    for name, limit in thresholds.items():
        if name == "leaks":
            if report.probes["leaks"] > limit:
                failures.append(f"leaks {report.probes['leaks']} > {limit:g}")
            continue
        value = report.overall.get(name)
        if value is None:
            failures.append(f"unknown metric {name!r} in thresholds")
        elif value < limit:
            failures.append(f"{name} {value:.4f} < {limit:.4f}")
    return failures


def to_markdown(report: EvalReport, failures: list[str] | None = None, misses: int = 15) -> str:
    cfg = report.config
    lines = [
        "# Retrieval evaluation",
        "",
        f"Embedder `{cfg.get('embedder', '?')}` · reranker `{cfg.get('reranker', '?')}` · "
        f"{cfg['graded']} graded questions + {report.probes['count']} access probes · "
        f"k={cfg['k']} · as of {cfg['as_of']} · {cfg['ms_per_query']} ms/query",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        *(f"| {name} | {value:.3f} |" for name, value in report.overall.items()),
        f"| access leaks | {report.probes['leaks']} |",
        "",
        "## By topic",
        "",
        "| Topic | n | recall@1 | recall@3 | recall@8 | MRR@8 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for topic, m in report.by_topic.items():
        lines.append(
            f"| {topic} | {int(m['n'])} | {m['recall@1']:.2f} | {m['recall@3']:.2f} | "
            f"{m['recall@8']:.2f} | {m['mrr@8']:.2f} |"
        )
    missed = [q for q in report.questions if q.graded and q.rank is None]
    if missed:
        lines += ["", f"## Misses (first {min(misses, len(missed))} of {len(missed)})", ""]
        for q in missed[:misses]:
            top = f"{q.hits[0].doc}: {q.hits[0].heading or '(no heading)'}" if q.hits else "none"
            lines.append(f"- `{q.id}` {q.question} → top: {top}")
    if report.probes["leaked"]:
        lines += ["", "## Access leaks", ""]
        lines += [
            f"- `{qid}` returned {', '.join(docs)}" for qid, docs in report.probes["leaked"].items()
        ]
    lines += ["", "## Result", ""]
    lines.append("PASS" if not failures else "FAIL: " + "; ".join(failures))
    return "\n".join(lines) + "\n"
