# LLD — Advanced RAG

## Ingestion (`ingest` queue, file-worker)
1. **Upload (ADR-0013).** `POST /api/v1/documents` streams the file through the BFF and API into Blob storage in 4 MiB blocks while hashing, and enforces these limits:
   - documents ≤ 100 MB (and ≤ 1,000 pages, checked at parse time)
   - questionnaires ≤ 5,000 rows (Phase 2)
   - the extension must be allowlisted and the magic bytes must match it
2. **Commit.** One transaction inserts the document row, its ACL and the audit event, and enqueues `ingest.process_document` (Procrastinate).
3. **`scan`.** Reads the Defender for Storage result tag in Azure, or calls ClamAV in local dev.
4. **`parse`.** Docling (layout, reading order, TableFormer, OCR) runs with a decompression-ratio cap, a timeout and defusedxml. The resulting DoclingDocument JSON is saved to Blob.
5. **`chunk`.**
   - Heading-aware chunks of 400–800 tokens, each prefixed with a breadcrumb (`Policy › Access Control › MFA`).
   - Tables stay whole when small. Large tables are split by rows with the header repeated.
   - Tables that span pages are stitched back together.
   - **SOC 2 reports:**
     - One `control_row` chunk per control, carrying `control_id`, `tsc_refs` (e.g. CC6.1), test, result and `exception_noted`.
     - The report period (which sets `valid_until`), opinion type, carve-outs and CUECs are extracted into `documents.soc2_meta`.
   - **Diagrams:** a caption is generated with the `vision` model.
6. **`embed`.**
   - Dense: Azure `text-embedding-3-large` @ 1536 dims via LiteLLM, batched, with a Redis cache keyed by text sha.
   - Sparse: `fastembed` `Qdrant/bm25`.
   - Vectors are also written as parquet to Blob, so Qdrant can be rebuilt without re-embedding.
7. **`upsert`.** Writes points to Qdrant and rows to Postgres `chunks`. Older document versions are marked `superseded`, and dependent library answers are marked stale.

**Past-questionnaire import:**
- Each Q/A row becomes a `library_answers` row plus a `library` point.
- A classification and ACL are **required** at import.

## Qdrant
- **Collections behind aliases:** `chunks_v1`/`library_v1` ← `chunks`/`library`. Re-embedding means building a v2 collection, then swapping the alias.
- **Vectors:**
  - `dense`: 1536, cosine, int8 scalar quantization. Queries use `rescore=true, oversampling=2.0`.
  - `bm25`: sparse, `modifier=idf`.
- **HNSW:** `m=0, payload_m=16`, which builds a graph per tenant.
- **Payload indexes:** `tenant_id` (keyword, `is_tenant=true`), `classification` (integer, range), `acl_groups`, `status`, `document_id`, `doc_version`, `frameworks`, `valid_until`.
- **Access:** collection-scoped JWT API keys.
- **Known limitation:** BM25 IDF is computed across all tenants in the collection. This is documented and accepted.

## RetrievalService — the single choke point
The filter is always built server-side; the LLM never supplies filters:
```
tenant_id == T
AND status == "active"
AND classification <= questionnaire.disclosure_level
AND acl_groups ANY (tenant.disclosable_groups ∪ {"all"})
```
**Pipeline:**
1. 2–3 query rewrites with the `fast` model.
2. Prefetch from `dense` (k=50) and `bm25` (k=50).
3. Fuse with RRF.
4. Rerank the top 20 at 512 tokens. TEI `bge-reranker-v2-m3` on a GPU pool is the default; Cohere Rerank on Foundry is optional.
5. Keep the top 8.
6. Re-check the results against Postgres ACLs (cached).

**Viewers:** each viewer is re-checked separately. A viewer who lacks access to a source sees "restricted source" in its place.

## Library reuse
1. Fetch candidates with cosine ≥ 0.85, then rerank them.
2. A `fast` **equivalence check** confirms the candidate has the same ask, same scope and same answer format.
3. The candidate's source chunk versions must still be current.
4. The threshold is tuned on labelled pairs to reach ≥ 0.98 precision.

## Citations
- **Format:** `{chunk_id, chunk_version, quote}`.
- **`verify_citations` (deterministic).** It checks two things:
  - The quote appears in the chunk text (normalized; fuzzy match ≥ 0.9).
  - The chunk is in the retrieved set.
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
