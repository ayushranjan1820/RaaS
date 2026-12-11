# LLD — Advanced RAG

## Ingestion (`ingest` queue, file-worker)
1. **Upload (ADR-0013).** `POST /api/v1/documents` streams the file through the BFF and API into Blob storage in 4 MiB blocks while hashing, and enforces these limits:
   - documents ≤ 100 MB (and ≤ 1,000 pages, checked at parse time)
   - questionnaires ≤ 5,000 rows (Phase 2)
   - the extension must be allowlisted and the magic bytes must match it
2. **Commit.** One transaction inserts the document row, its ACL and the audit event, and enqueues `ingest.process_document` (Procrastinate).
Statuses: `uploaded → scanning → parsing → indexing → indexed`, or `quarantined` (malware) or `failed` (deterministic error, or retries exhausted). Code: `apps/worker/src/raas_worker/ingest/`.

3. **`scan`** (`scanning.py`).
   - Azure: reads Defender for Storage's blob index tag. A missing tag means the scan is pending, so the job retries.
   - Local: ClamAV INSTREAM, or `none`.
   - A malicious verdict sets `quarantined`, and the document is never parsed.
4. **`parse`** (`parsing.py`, ADR-0014).
   - Built-in parsers for Markdown, text, DOCX (zip-bomb checks first) and PDF (pypdfium2, page furniture removed, 1,000-page cap).
   - Docling (layout, TableFormer, OCR, bboxes) plugs in later behind the same `ParsedDocument` contract.
   - The parse is saved to `v<n>/parsed.json.gz`.
5. **`chunk`** (`chunking.py`).
   - Heading-aware: paragraphs under one heading path are packed up to 800 estimated tokens, and a heading change starts a new chunk. `heading_path` is stored separately.
   - **Embedding input vs stored text:** the embedding input is `breadcrumb + text`. The stored `text` is the raw passage that citation quotes are checked against.
   - **Tables:** small tables stay whole. Large tables are split by rows with the header repeated. Stitching tables across pages needs Docling.
   - **SOC 2 reports:**
     - A table whose header names a control column and a test/result column yields one `control_row` chunk per row, carrying `control_id`, `tsc_refs` (e.g. CC6.1) and `exception_noted` ("no exceptions noted" counts as false).
     - The report type, period and opinion are extracted into `documents.meta.soc2` (`soc2.py`), with exception and control-row counts.
     - When no `valid_until` was given, it becomes the period end plus 12 months.
     - Carve-outs and CUECs come later.
   - **Diagrams:** a caption is generated with the `vision` model (later).
6. **`embed`.**
   - Dense: Azure `text-embedding-3-large` @ 1536 dims via LiteLLM (`RAAS_EMBEDDING_*`), in batches of 64, retrying 408/429/5xx.
   - Sparse: our own BM25 encoder (`raas_core.sparse`, ADR-0014).
   - Vectors are also written to `v<n>/embeddings.jsonl.gz`, so Qdrant can be rebuilt without re-embedding.
7. **`index`.**
   - Chunk ids are `uuid5(document, version, ordinal)`, so a re-run replaces chunks rather than duplicating them.
   - Points are replaced first. Then, in one transaction holding the document row lock, the chunk rows are replaced, the status becomes `indexed`, and the document's *current* classification, ACL and validity are re-published to the points.
   - **Concurrent edits:** an ACL edit made during embedding is never lost. A document deleted during indexing has its points removed.
   - **Later:** older document versions marked `superseded` and dependent library answers marked stale (versioning).

**Retries:** procrastinate, 8 retries with 2ⁿ-second back-off. `IngestError` marks the document failed immediately. The last failed retry marks it failed with a generic message.

**Other tasks:**
- `ingest.sync_document_payload` copies classification, ACL and validity to the points after a PATCH.
- `ingest.delete_document` purges the points, the blob prefix (all versions and artifacts) and the row (chunks cascade).

**Past-questionnaire import:**
- Each Q/A row becomes a `library_answers` row plus a `library` point.
- A classification and ACL are **required** at import.

## Qdrant
- **Collections behind aliases:** `chunks_v1`/`library_v1` ← `chunks`/`library`. Re-embedding means building a v2 collection, then swapping the alias.
- **Shared instances:** `RAAS_QDRANT_COLLECTION_PREFIX` (e.g. `staging_`) prefixes every collection and alias, so environments, or a test run, can share one Qdrant without touching each other's data.
- **Startup check:** an existing collection whose dense size or distance differs from `RAAS_EMBEDDING_DIM` is refused (`VectorConfigError`, with the fix in the message). Otherwise every upsert would fail and retry.
- **Vectors:**
  - `dense`: 1536, cosine, int8 scalar quantization. Queries use `rescore=true, oversampling=2.0`.
  - `bm25`: sparse, `modifier=idf`.
- **HNSW:** `m=0, payload_m=16`, which builds a graph per tenant.
- **Payload indexes:** `tenant_id` (keyword, `is_tenant=true`), `classification` and `doc_version` (integer), `acl_groups`, `status`, `document_id`, `kind`, `control_id` (keyword). `frameworks` and `valid_until` come with the library collection.
- **Payload:** document id and version, ordinal, kind, status, heading path, pages, control id, TSC refs, `exception_noted`, plus the access fields (classification, ACL groups, valid_until). **Chunk text is not stored in Qdrant**: hits are resolved against Postgres, which RLS protects.
- **Code:** `raas_core.retrieval.vectorstore` is the only module allowed to import the Qdrant client (ruff banned-api). Every call takes a tenant id and adds it to the filter itself.
- **Access:** collection-scoped JWT API keys.
- **Known limitation:** BM25 IDF is computed across all tenants in the collection. This is documented and accepted.

## RetrievalService — the single choke point
Code: `raas_core.retrieval.service`. Every caller passes an **`AccessScope`** built server-side from the principal. Callers never pass filter conditions, and neither does the LLM.

| Principal | Scope |
|---|---|
| Questionnaire run (`AccessScope.for_disclosure`) | `classification ≤ disclosure_level`, `acl_groups ANY (tenant.disclosable_groups ∪ {"all"})`, expired evidence excluded |
| Viewer (`AccessScope.for_viewer`) | curators: every group; others: `{"all"} ∪ their groups`; any classification |

**Rules every scope follows:**
- `narrowed()` can only tighten a scope (lower the classification, intersect groups, limit to documents or chunk kinds, exclude expired). It never widens one.
- Every scope adds `tenant_id == T` (through the vector store) and `status == "active"`.

**Pipeline:**
1. **Queries:** the question plus optional rewrites. Rewrites with the `fast` model arrive with the LLM client in Phase 2.
2. **Per query:** `dense` and `bm25` prefetch (`RAAS_RETRIEVAL_PREFETCH`, default 50), under the same filter, fused with RRF in Qdrant.
3. **Across queries:** RRF (k = 60).
4. **Postgres re-check (source of truth).** A hit is kept only if all of these hold:
   - the document is `indexed`;
   - the chunk version equals the document version;
   - the classification and ACL still satisfy the scope;
   - validity holds where required.
   Drifted points are dropped and counted. An ACL change whose sync job hasn't run yet can therefore never leak.
5. **Rerank** the top `RAAS_RERANK_CANDIDATES` (20) with TEI `bge-reranker-v2-m3` (inputs truncated to 512 tokens). If the reranker fails, the fused order is kept and the result reports `reranked: false`: an outage degrades quality, not availability. Cohere Rerank on Foundry stays optional.
6. **Keep** the top `limit` (default 8).

**Errors:** an embedding or Qdrant outage raises `RetrievalUnavailableError`. The API answers 503 (problem+json).

**API:**
- `POST /api/v1/search` serves the playground. Results are what the user may see. `external: true` previews a questionnaire run: disclosable groups only, expired evidence excluded. Query text is never logged.
- `GET /api/v1/chunks/{id}` serves the citation viewer. It is re-checked per viewer and returns 404 for both "hidden" and "missing", so the existence of a passage never leaks. A viewer without access sees "restricted source" in the UI.

## Library reuse
1. Fetch candidates with cosine ≥ 0.85, then rerank them.
2. A `fast` **equivalence check** confirms the candidate has the same ask, same scope and same answer format.
3. The candidate's source chunk versions must still be current.
4. The threshold is tuned on labelled pairs to reach ≥ 0.98 precision.

## Citations
- **Format:** `{chunk_id, chunk_version, quote}`.
- **`verify_citations` (deterministic; `raas_core.retrieval.citations`).** It checks two things:
  - The chunk is in the retrieved set (`not_retrieved` otherwise).
  - The quote appears in the chunk text. Matching is exact after normalisation (NFKC, typographic quotes and dashes, whitespace, case). Failing that, a fuzzy alignment (rapidfuzz) scoring ≥ 0.9 is accepted, which tolerates parser noise. Quotes under 24 characters must match exactly. A dropped or invented word fails.
  - The matched span is returned as offsets into the original chunk text, for highlighting.
- **Support check.** The `judge` model scores whether each cited quote actually supports its claim.
- **Metrics:**
  - quote-exists rate (target 100 %)
  - supported-citation precision (target ≥ 0.90)

## Evals
**Golden set:** a synthetic "Acme Cloud" tenant with about 200 questions, each with gold chunk IDs. Building it takes 3–5 SME-days.

**Metrics:**
- recall@8 and MRR
- supported-citation precision
- groundedness
- abstention correctness
- library-reuse precision
- ECE

**When they run:**
- A smoke subset on every PR, using cached embeddings.
- The full suite nightly.
