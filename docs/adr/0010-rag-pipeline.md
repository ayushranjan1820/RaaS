# ADR-0010: RAG pipeline: Docling, hybrid search, cross-encoder rerank, deterministic citations

- **Status:** Accepted; the upload path is superseded by ADR-0013; parsing, sparse vectors and embedding artifacts are amended by ADR-0014
- **Date:** 2026-12-10

## Context
Answers must cite exact paragraphs in messy multi-column PDFs, SOC 2 control tables and past spreadsheets.

## Decision
- **Parsing:** Docling, which gives layout, reading order, tables, OCR and page + bbox provenance. SOC 2 control rows become `control_row` chunks carrying `exception_noted`.
- **Embeddings:**
  - Dense: Azure `text-embedding-3-large` @ 1536 dims.
  - Sparse: BM25 (our own encoder; `fastembed` has no Python 3.15 build, see ADR-0014).
  - Vectors are also stored in Blob (gzip JSONL, ADR-0014), so Qdrant can be rebuilt.
- **Search:** Qdrant prefetch dense + sparse → RRF → TEI `bge-reranker-v2-m3` (GPU) on the top 20 → keep 8.
- **Citations:** `{chunk_id, chunk_version, quote}`, verified deterministically, then checked for support by a judge from a different model family. The Claude Citations API isn't used because it is incompatible with structured outputs.
- **Library reuse:** candidates at ≥ 0.85 are reranked, then pass an LLM equivalence check and a freshness check.

## Consequences
- High-precision citations and auditable provenance.
- The reranker needs a GPU node pool. Cohere Rerank on Foundry is the alternative.

## Alternatives considered
- Dense-only search: misses exact control IDs and terms.
- LLM-only reranking: costly and slow at 300 questions.
- Azure Document Intelligence as the default: kept optional for poor scans.
