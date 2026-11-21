# API reference

The local server defaults to `http://127.0.0.1:8000`. Routes are implemented in
`crosslens/api.py`; request handling delegates to `CrossLensService`.

All API errors use `{"error": "message"}`. JSON routes require
`Content-Type: application/json`. Uploads require multipart form data with a
`file` field. The default upload size cap is 50 MiB.

## Health and documents

### `GET /api/health`

Returns API/storage health, stored document and chunk counts, and configured
model names. It does not claim that Ollama or either model is currently
reachable.

### `GET /api/documents`

Returns `{"documents": [...]}` ordered newest first. Each row has document ID,
filename, status, timestamps, page/chunk counts, metadata, and a processing
error when one occurred.

### `POST /api/documents`

Multipart PDF upload using a `file` field. Accepts only `.pdf` filenames with a
PDF signature and content under the configured upload limit. Returns HTTP 201
with `{"document": {...}}` after synchronous extraction/indexing.

Document statuses are `processing`, `ready`, and `failed`. A missing embedding
service does not fail ingestion; metadata marks embeddings unavailable and
keyword search remains available.

### `GET /api/documents/{id}`

Returns `{"document": {..., "pages": [...]}}`. Page entries include page number,
normalized page text, extracted tables, and extracted image metadata.

### `GET /api/documents/{id}/file`

Returns the original PDF with `application/pdf` for source inspection.

### `DELETE /api/documents/{id}`

Deletes the matching document record, FTS entries, indexed chunks, evidence,
and ID-scoped files. Returns `{"deleted": true}`; returns 404 for an unknown
ID.

## Retrieval

### `GET /api/search?q={query}&document_id={id}`

`q` is required. `document_id` may be repeated to restrict the search to one or
more documents. Returns:

```json
{
  "results": [
    {
      "evidence_id": "document_P1_C1",
      "document_id": "document",
      "filename": "policy.pdf",
      "page_number": 1,
      "section_heading": null,
      "quote": "Original indexed passage text"
    }
  ],
  "retrieval": {
    "mode": "hybrid",
    "embedding_warning": null
  }
}
```

`mode` is `hybrid`, `keyword_only`, or `none`. `document_ids` supplied to POST
routes must be an array of non-empty strings and must identify stored documents.

## Consultation and verification

### `POST /api/chat`

Request:

```json
{
  "query": "What does the policy say about water damage?",
  "document_ids": ["optional-document-id"],
  "conversation_id": "optional-existing-conversation-id"
}
```

`document_ids` and `conversation_id` are optional. If no conversation ID is
provided, a new persistent conversation is created. The response includes
`conversation_id`, `answer`, `status`, `citations`, and `retrieval`. Each
citation contains the evidence ID, document ID, filename, page number, optional
section heading, and exact passage text.

If no passages are found, the endpoint returns `INSUFFICIENT EVIDENCE` without
calling the generation model. If the model is unavailable after retrieval, the
endpoint returns HTTP 503.

### `POST /api/verify`

Request:

```json
{
  "claim": "The policy covers accidental water damage.",
  "document_ids": ["optional-document-id"]
}
```

Returns the claim, one verification status, reasoning, supporting,
contradicting, and qualifying evidence arrays, missing information, and
retrieval metadata. Citations are always resolved to retrieved source records.
Model judgments still require human review; this endpoint is not a deterministic
legal or financial decision engine. Exact full-sentence matches are handled
deterministically and only establish that a retrieved document states the
claim; other conclusions remain model-assisted.

## Evidence graph

### `GET /api/evidence/graph?document_id={id}`

Returns `{"nodes": [...], "edges": [...]}`. Repeating `document_id` filters the
graph. Current node types are `document` and `source_passage`; the only current
edge type is `CONTAINS`.

## HTTP status overview

- `200`: successful read, search, chat, verification, or deletion.
- `201`: PDF accepted and processed.
- `400`: malformed request, invalid JSON, or invalid filter/query.
- `404`: unknown document, conversation, or route.
- `413`: request exceeds the configured request-body limit.
- `415`: upload is not multipart form data.
- `422`: PDF could not be processed.
- `503`: Ollama generation is unavailable.

The service is intentionally local-only and currently has no authentication,
authorization, rate limiting, or API version prefix.
