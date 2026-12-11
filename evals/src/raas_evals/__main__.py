"""
Command line:
    uv run python -m raas_evals lint
    uv run python -m raas_evals retrieval [--embedder hash|litellm] [--reranker none|tei]
                                          [--cache PATH [--offline]] [--check] [--out DIR]
    uv run python -m raas_evals answers [--llm offline|litellm] [--embedder ...] [--reranker ...]
                                        [--check] [--out DIR]

`retrieval` and `answers` need a migrated Postgres (RAAS_DATABASE_URL, the raas_app role) and Qdrant
(RAAS_QDRANT_URL, or ":memory:"). It works in its own tenant ("acme-eval"), in collections
prefixed "eval_", and with a temporary blob store, so it never touches real tenants' data.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from raas_core import db
from raas_core.embeddings import Embedder, create_embedder
from raas_core.llm.client import LLMClient
from raas_core.retrieval.rerank import create_reranker
from raas_core.retrieval.service import RetrievalService
from raas_core.retrieval.vectorstore import create_vector_store
from raas_core.settings import Settings, get_settings
from raas_core.storage import LocalBlobStore
from raas_evals.answers import (
    DEFAULT_ANSWERS,
    answers_markdown,
    check_answers,
    evaluate_answers,
    lint_answers,
    load_answers,
)
from raas_evals.cache import CachingEmbedder
from raas_evals.golden import (
    DEFAULT_CORPUS,
    DEFAULT_GOLDEN,
    EVALS_ROOT,
    lint,
    load_corpus,
    load_golden,
)
from raas_evals.retrieval import check, evaluate, index_corpus, to_markdown
from raas_worker.ingest.pipeline import IngestDeps
from raas_worker.ingest.scanning import NoopScanner

DEFAULT_THRESHOLDS = EVALS_ROOT / "thresholds.toml"
DEFAULT_OUT = EVALS_ROOT / "reports"
EVAL_COLLECTION_PREFIX = "eval_"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="raas_evals", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    lint_p = sub.add_parser("lint", help="validate the corpus manifest and golden set")
    lint_p.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    lint_p.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)

    run = sub.add_parser("retrieval", help="ingest the corpus and score retrieval")
    run.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    run.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    run.add_argument(
        "--embedder", choices=["hash", "litellm"], help="default: RAAS_EMBEDDING_BACKEND"
    )
    run.add_argument("--reranker", choices=["none", "tei"], help="default: RAAS_RERANKER_BACKEND")
    run.add_argument("--cache", type=Path, help="embedding cache (gzip JSONL) to replay/record")
    run.add_argument("--offline", action="store_true", help="fail on an embedding-cache miss")
    run.add_argument("--k", type=int, default=8)
    run.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS)
    run.add_argument("--profile", help="threshold profile (default: the embedder backend)")
    run.add_argument("--check", action="store_true", help="exit 1 if a threshold is missed")
    run.add_argument("--out", type=Path, default=DEFAULT_OUT, help="report directory")

    ans = sub.add_parser("answers", help="ingest the corpus and score drafted answers")
    ans.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    ans.add_argument("--golden", type=Path, default=DEFAULT_ANSWERS)
    ans.add_argument("--llm", choices=["offline", "litellm"], help="default: RAAS_LLM_BACKEND")
    ans.add_argument(
        "--embedder", choices=["hash", "litellm"], help="default: RAAS_EMBEDDING_BACKEND"
    )
    ans.add_argument("--reranker", choices=["none", "tei"], help="default: RAAS_RERANKER_BACKEND")
    ans.add_argument("--threshold", type=float, default=0.90, help="review threshold")
    ans.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS)
    ans.add_argument("--profile", help="threshold profile (default: answers-<llm backend>)")
    ans.add_argument("--check", action="store_true", help="exit 1 if a threshold is missed")
    ans.add_argument("--out", type=Path, default=DEFAULT_OUT, help="report directory")
    return parser


def load_thresholds(path: Path, profile: str) -> dict[str, float]:
    raw: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    if profile not in raw:
        raise SystemExit(f"no threshold profile {profile!r} in {path}")
    return {str(k): float(v) for k, v in raw[profile].items()}


def eval_settings(embedder: str | None, reranker: str | None) -> Settings:
    base = get_settings()
    update: dict[str, Any] = {
        "qdrant_collection_prefix": base.qdrant_collection_prefix + EVAL_COLLECTION_PREFIX
    }
    if embedder:
        update["embedding_backend"] = embedder
    if reranker:
        update["reranker_backend"] = reranker
    return base.model_copy(update=update)


async def run_retrieval(args: argparse.Namespace) -> int:
    corpus = load_corpus(args.corpus)
    questions = load_golden(args.golden)
    problems = lint(corpus, questions)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 2
    settings = eval_settings(args.embedder, args.reranker)
    profile = args.profile or settings.embedding_backend
    thresholds = load_thresholds(args.thresholds, profile) if args.check else {}

    model = f"{settings.embedding_backend}:{settings.embedding_model}:{settings.embedding_dim}"
    embedder: Embedder = create_embedder(settings)
    if args.cache:
        embedder = CachingEmbedder(embedder, args.cache, model=model, offline=args.offline)
    reranker = create_reranker(settings)
    vectors = create_vector_store(settings)
    db.init_engine(settings)
    try:
        with tempfile.TemporaryDirectory(prefix="raas-eval-blobs-") as blobs:
            deps = IngestDeps(LocalBlobStore(blobs), NoopScanner(), embedder, await vectors.ready())
            slugs = await index_corpus(corpus, deps)
            service = RetrievalService(vectors, embedder, reranker, settings)
            report = await evaluate(
                corpus,
                questions,
                service,
                slugs,
                k=args.k,
                config={
                    "embedder": model,
                    "reranker": settings.reranker_backend,
                    "profile": profile,
                    "documents": len(slugs),
                },
            )
    finally:
        await embedder.close()
        await reranker.close()
        await vectors.close()
        await db.dispose_engine()

    failures = check(report, thresholds)
    markdown = to_markdown(report, failures)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"retrieval-{profile}.json").write_text(
        json.dumps(report.to_json(), indent=2) + "\n", encoding="utf-8"
    )
    (args.out / f"retrieval-{profile}.md").write_text(markdown, encoding="utf-8")
    print(markdown)
    return 1 if failures else 0


async def run_answers(args: argparse.Namespace) -> int:
    corpus = load_corpus(args.corpus)
    golden = load_answers(args.golden)
    problems = lint_answers(corpus, golden)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 2
    settings = eval_settings(args.embedder, args.reranker)
    if args.llm:
        settings = settings.model_copy(update={"llm_backend": args.llm})
    profile = args.profile or f"answers-{settings.llm_backend}"
    thresholds = load_thresholds(args.thresholds, profile) if args.check else {}

    embedder: Embedder = create_embedder(settings)
    reranker = create_reranker(settings)
    vectors = create_vector_store(settings)
    db.init_engine(settings)
    try:
        with tempfile.TemporaryDirectory(prefix="raas-eval-blobs-") as blobs:
            deps = IngestDeps(LocalBlobStore(blobs), NoopScanner(), embedder, await vectors.ready())
            slugs = await index_corpus(corpus, deps)
            service = RetrievalService(vectors, embedder, reranker, settings)
            report = await evaluate_answers(
                corpus,
                golden,
                service,
                LLMClient(settings),
                slugs,
                threshold=args.threshold,
                config={
                    "llm": settings.llm_backend,
                    "embedder": f"{settings.embedding_backend}:{settings.embedding_model}",
                    "reranker": settings.reranker_backend,
                    "profile": profile,
                },
            )
    finally:
        await embedder.close()
        await reranker.close()
        await vectors.close()
        await db.dispose_engine()

    failures = check_answers(report, thresholds)
    markdown = answers_markdown(report, failures)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{profile}.json").write_text(
        json.dumps(report.to_json(), indent=2) + "\n", encoding="utf-8"
    )
    (args.out / f"{profile}.md").write_text(markdown, encoding="utf-8")
    print(markdown)
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "lint":
        corpus, questions = load_corpus(args.corpus), load_golden(args.golden)
        problems = lint(corpus, questions)
        answers = load_answers(DEFAULT_ANSWERS)
        problems += lint_answers(corpus, answers)
        for p in problems:
            print(p, file=sys.stderr)
        probes = sum(1 for q in questions if q.is_probe)
        status = "OK" if not problems else f"{len(problems)} problem(s)"
        print(f"{len(corpus.documents)} documents, {len(questions)} questions ", end="")
        print(f"({probes} access probes), {len(answers)} answer questions: {status}")
        return 1 if problems else 0
    if args.command == "answers":
        return asyncio.run(run_answers(args))
    return asyncio.run(run_retrieval(args))


if __name__ == "__main__":
    raise SystemExit(main())
