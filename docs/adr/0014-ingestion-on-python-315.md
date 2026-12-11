# ADR-0014: Ingestion on Python 3.15: built-in parsers, own BM25, JSONL embedding artifacts

- **Status:** Accepted
- **Date:** 2026-12-11
- **Amends:** the parsing, sparse-vector and embedding-artifact choices in ADR-0010 and the RAG LLD

## Context
ADR-0010 named Docling for parsing, `fastembed` `Qdrant/bm25` for sparse vectors, and parquet in Blob for stored embeddings. Building Phase 1 on Python 3.15.2 (the standard set by the toolchain change) turned up these limits:

- **`fastembed`** needs `onnxruntime`, which has no cp315 wheel. It cannot be installed.
- **Docling:** `docling-slim`, `docling-parse` and `docling-ibm-models` (with torch) resolve on 3.15, but `docling-slim[standard]` does not. The layout and table models are also downloaded from Hugging Face on first use. Our network policy does not allow that host, and the hardened file-worker image should not fetch models at run time.
- **Parquet** (pyarrow) adds about 100 MB to the image just to write one artifact per document.

## Decision
- **Parsers.** The file-worker ships built-in parsers behind a `ParsedDocument` contract (ordered heading, paragraph and table blocks, with page numbers):
  - Markdown and plain text: headings, lists, pipe tables.
  - DOCX: python-docx in body order, with real heading styles and tables. A zip-bomb check (uncompressed size and ratio) runs before any XML is parsed.
  - PDF: pypdfium2 text per page. Repeated page furniture (headers, footers, page numbers) is removed, and numbered or upper-case short lines become headings. Documents are capped at 1,000 pages.
- **Docling later, same contract.** A Docling adapter is added to the file-worker image, with models baked in at build time. It brings layout, reading order, TableFormer, OCR and bounding boxes. No consumer of `ParsedDocument` changes. Until then:
  - **Scanned PDFs fail clearly:** "No text could be extracted". They are not indexed empty.
  - **PDF tables come through as text lines.** SOC 2 `control_row` chunks are produced for Markdown and DOCX reports (and for PDFs once the Docling adapter lands).
  - **Chunks carry page ranges but no bounding boxes** (`chunks.bboxes` stays `[]`).
- **Sparse vectors: our own BM25** (`raas_core.sparse`).
  - Documents get BM25 term-frequency weights (k1 = 1.2, b = 0.75, average length 256 tokens). Queries get 1.0 per distinct term.
  - Qdrant applies IDF (`modifier=idf`), which mirrors `Qdrant/bm25` without stemming.
  - Term ids are a stable 31-bit BLAKE2b hash, so every process and release agrees on them. Changing the tokenizer means re-indexing (new collection, then an alias swap).
- **Embedding artifacts:** gzip JSONL (`v<n>/embeddings.jsonl.gz`: id, ordinal, dim, vector), written next to `v<n>/parsed.json.gz`. Qdrant can be rebuilt from Postgres chunks plus these files without re-embedding.
- **Keyless local development.**
  - `RAAS_EMBEDDING_BACKEND=hash`: a deterministic, lexical feature-hashing embedder.
  - `RAAS_MALWARE_SCANNER=none`.
  - Settings refuse both in dev, staging and prod.
  - The local scanner option is ClamAV (`docker compose --profile scan`).
- **Malware verdicts in Azure.** Defender for Storage writes `Malware Scanning scan result` to the blob index tag. The worker reads it before parsing:
  - A missing tag means the scan is still pending, so the job retries.
  - Anything other than "No threats found" quarantines the document.
  - Bicep grants the worker identity a minimal custom role for tag reads.

## Consequences
- **Upside:**
  - Ingestion runs today on the mandated runtime, with no model downloads and a small image.
  - The chunker, SOC 2 handling, vector schema and retrieval are independent of the parser, so Docling slots in later.
- **Downside:**
  - Without Docling, citations of PDFs can name a page but cannot highlight a region.
  - Complex PDF layouts (multi-column pages, tables) are read in text order only.
  - No OCR.
- **Re-check:** wheel availability for onnxruntime and `docling-slim[standard]` on cp315. If they become available, `fastembed` stays unnecessary. Docling is then added in its adapter.

## Alternatives considered
- **Pinning the file-worker to an older Python:** splits the toolchain the team standardised on, and still needs the model-download decision.
- **Azure Document Intelligence as the default parser:** sends confidential documents to another service and costs money per page. It stays optional for poor scans.
- **Calling Qdrant's server-side BM25 inference:** depends on the Qdrant version and edition; our encoder works with any Qdrant ≥ 1.11.
