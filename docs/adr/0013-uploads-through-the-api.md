# ADR-0013: Uploads stream through the API into private blob storage

- **Status:** Accepted
- **Date:** 2026-12-11
- **Supersedes:** the SAS direct-upload step in ADR-0010 and the RAG LLD

## Context
The Phase 0 design had the browser upload files straight to Blob with a short-lived SAS URL:
`POST /documents:init` → SAS PUT → `POST /documents/{id}:complete`.

That design conflicts with the storage hardening already in Bicep:
- **Private only:** in staging and prod the storage account has `publicNetworkAccess: Disabled`, so a browser on the internet cannot reach it at all.
- **No shared keys:** `allowSharedKeyAccess` is false. Only user-delegation SAS tokens would work.
- **CORS:** direct uploads need CORS rules on the account.

## Decision
- **One request.** `POST /api/v1/documents` (multipart) goes browser → Next.js BFF → API → Blob over the private endpoint.
- **Streaming.** The API copies the body in 4 MiB staged blocks while hashing (SHA-256) and enforcing `RAAS_MAX_UPLOAD_BYTES` (100 MB). An oversized upload is aborted before the block list is committed.
- **Server-side type checks.** The file type is decided by the server: the extension must be allowlisted (pdf, docx, md, txt) and its magic bytes must match. Text files must be UTF-8 with no NUL bytes. The client's Content-Type is ignored.
- **One transaction.** The document row, ACL, audit event and `ingest.process_document` job commit together. If the transaction fails, the blob is deleted.
- **Key layout.** `tenants/<tenant>/documents/<document>/v<version>/<name>` in the `documents` container. The original and every derived artifact (parsed JSON, parquet embeddings) share the document prefix, so purging a document or a tenant is one prefix delete.
- **Auth.** Entra ID through workload identity in Azure. A connection string is allowed only for Azurite in local and test environments; settings validation refuses it elsewhere.
- **Duplicates.** Uploading content that matches a live document's SHA-256 returns `409` with the existing document's id.

## Consequences
- **Upside:**
  - Works unchanged in private-only and public storage modes.
  - No CORS, no SAS minting, and no browser-visible storage endpoint.
  - Size, type and ACL are validated before anything is queued.
- **Downside:**
  - Upload bytes pass through two of our hops (BFF and API), which costs bandwidth and needs request-size and timeout settings on the ingress and BFF (100 MB).
  - The API pod needs a writable `/tmp`, because Starlette spools multipart bodies over 1 MB to disk. `/tmp` is an `emptyDir` in the chart.
- **Phase 5 purge:** with blob versioning enabled, a prefix delete keeps previous versions until the retention policy expires them. The tenant offboarding purge must also delete versions.
