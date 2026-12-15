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
- Supports optional query parameter `?conversation_id={id}` to filter documents strictly attached to a specific consultation workspace.

### `POST /api/documents`

Multipart upload using a `file` field. Supports PDF, plain text (`.txt`), Markdown (`.md`), spreadsheets (`.csv`, `.tsv`), structured JSON (`.json`), and images (`.png`, `.jpg`, `.jpeg`, `.webp`).
- Supports optional query parameter or form field `conversation_id={id}` to scope the document to a specific conversation.
- **Synchronous Mode (default):** Processes the document inline and returns HTTP 201 with `{"document": {...}}`.
- **Asynchronous Background Mode (`?async=true`):** Enqueues the ingestion task in the thread-safe background job queue and returns HTTP 202 Accepted immediately with `{"job": {"id": "...", "status": "pending", "progress": 10, "step": "..."}}`.

Document statuses are `processing`, `ready`, and `failed`. A missing embedding
service does not fail ingestion; metadata marks embeddings unavailable and
keyword search remains available.

### `GET /api/jobs`

Returns list of recent background jobs: `{"jobs": [...]}` with job ID, type (`document_ingestion`, etc.), status (`pending`, `processing`, `completed`, `failed`), progress percentage (0-100), current processing step, and timestamps.

### `GET /api/jobs/{id}`

Returns `{"job": {...}}` with real-time progress details, current step description, and the resulting document record upon completion (or error message if failed).

### `GET /api/documents/{id}`

Returns `{"document": {..., "pages": [...], "knowledge": {...}}}`. Page entries include page number,
normalized page text, extracted tables, and extracted image metadata. `knowledge` contains
structured facts, claims, entities, and relationships with quote provenance.

### `GET /api/documents/{id}/file`

Returns the original PDF with `application/pdf` for source inspection.

### `GET /api/documents/{id}/images/{image_id}`

Serves the extracted binary image (e.g. `image/png`, `image/jpeg`) associated with the document.

### `POST /api/documents/{id}/images/{image_id}/analyze`

Performs multimodal visual question answering or condition analysis on the specified image.
Request body: `{"prompt": "Optional question or inspection instruction", "model": "optional-vision-model"}`.
Returns `{"document_id": "...", "image_id": "...", "model": "...", "analysis": "..."}`.

### `GET /api/documents/{id}/knowledge`

Returns extracted structured facts, coverage claims, domain entities (amounts, dates, references),
and relationships with exact source quotes and validation status.

### `DELETE /api/documents/{id}`

Deletes the matching document record, FTS entries, indexed chunks, evidence,
extracted knowledge, and ID-scoped files. Returns `{"deleted": true}`; returns 404 for an unknown
ID.

## Conversations

### `GET /api/conversations`

Returns `{"conversations": [...]}` ordered by most recently updated. Each conversation includes ID,
title, status (`ACTIVE` or `DELETING`), created/updated timestamps, message count, attached document count,
and a preview of the latest message.

### `POST /api/conversations`

Creates a new conversation workspace.
- **Request Body (optional):** `{"title": "Optional Title"}`.
- **Response:** HTTP 201 with `{"conversation": {...}}`.

### `PATCH /api/conversations/{id}` (or `PUT /api/conversations/{id}`)

Renames an existing conversation.
- **Request Body:** `{"title": "New Title"}`.
- **Response:** HTTP 200 with `{"conversation": {...}}`.

### `GET /api/conversations/{id}`

Returns `{"conversation_id": "...", "conversation": {...}, "messages": [...], "documents": [...]}` containing
full conversation metadata, chronological message history with citations, and all attached documents.

### `GET /api/conversations/{id}/documents`

Returns `{"documents": [...]}` containing all documents strictly attached to this conversation.

### `POST /api/conversations/{id}/documents`

Uploads and ingests a document directly scoped to the specified conversation workspace.

### `DELETE /api/conversations/{id}`

Executes the verified 9-stage deletion protocol: permanently purges original files, processed output,
intermediate working files, vector embeddings, graph nodes, and cascading SQLite records.
- **Response:** HTTP 200 with `{"deleted": true, "receipt": {"conversation_id": "...", "status": "DELETED", "deleted_documents": N, "files_removed": M, "verified": true}}`.
- For full details, see [docs/DATA_PRIVACY_AND_DELETION.md](file:///c:/Users/NITRO%205/OneDrive/Desktop/CrossLensAI/docs/DATA_PRIVACY_AND_DELETION.md).

## Claim bundles and document roles

- `PATCH /api/documents/{id}`: sets any of `role`, `policy_version`, `effective_from`, `effective_to`, `parent_policy_document_id` (uploads also accept a `role` form field).
- `POST /api/conversations/{id}/bundles`: creates a bundle from `name` and optional `claim_number`.
- `GET /api/conversations/{id}/bundles`: lists the conversation's bundles.
- `GET /api/bundles/{id}`: returns a bundle with its documents grouped by role.
- `PATCH /api/bundles/{id}`: sets `selected_policy_document_id` to a policy in the bundle, or null to clear it.
- `DELETE /api/bundles/{id}`: deletes the bundle but keeps its documents.
- `POST /api/bundles/{id}/documents`: attaches `document_id`, which must be in the same conversation and not in another bundle.
- `DELETE /api/bundles/{id}/documents/{document_id}`: removes a document from the bundle and deletes its photo results there; the document itself is kept.
- `GET /api/bundles/{id}/policies`: lists the bundle's policies with version, dates, and which one is selected.
- `GET /api/bundles/{id}/review`: runs the mandatory checks and returns a status (`passed`, `failed`, `skipped`, `manual`) and reason for each.
- `POST /api/bundles/{id}/observations`: runs the vision model on each photo, stores the parts it reports, and returns a count or error per photo. Add `?async=true` to run it as a background job (HTTP 202 with `job`).
- `GET /api/bundles/{id}/observations`: lists stored observations and the latest errors grouped by photo, plus the running `job` or null.
- `GET /api/bundles/{id}/evidence-links`: lists each CSV/TSV estimate line with the photos that show that part. The status is `VERIFIED` if a photo shows damage, `REQUIRES HUMAN REVIEW` if the part is visible without clear damage, and `INSUFFICIENT EVIDENCE` if no photo shows it.
- `POST /api/bundles/{id}/analyze`: links and compares the bundle's documents, then stores and returns the links and findings. It uses stored photo observations and does not run the vision model.
- `GET /api/bundles/{id}/findings`: lists the stored findings with label, summary, sources, formula, inputs and link IDs. `analyzed_at` is null if the bundle has not been analyzed since it last changed.
- `GET /api/evidence/graph?bundle_id={id}`: returns the graph for one bundle, including `supports` and `contradicts` edges with their `link_id`.
- `POST /api/chat` and `POST /api/verify` accept an optional `bundle_id`, which limits the search to the bundle's claim form, estimate, photos, selected policy, and that policy's amendments.

## Verifications

### `GET /api/verifications`

Returns list of completed claim verification audit records ordered by most recent, containing
the investigated claim, status, reasoning, supporting/contradictory/qualifying citations,
and missing information.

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
  "claim": "The claim of $12,500 is within the $25,000 policy limit.",
  "document_ids": ["optional-document-id"]
}
```

Returns the claim, verification status (`VERIFIED`, `CONTRADICTED`, `PARTIALLY VERIFIED`, `REQUIRES HUMAN REVIEW`, or `INSUFFICIENT EVIDENCE`), reasoning, supporting, contradicting, and qualifying evidence arrays, missing information, retrieval metadata, and `deterministic_analysis`.

When the claim asserts mathematical, numerical, deductible, limit, or temporal conditions, the **Deterministic Financial & Insurance Engine** performs exact arithmetic verification, returning:
```json
"deterministic_analysis": {
  "is_applicable": true,
  "status": "VERIFIED",
  "rule_type": "numerical_comparison",
  "formula": "$12,500.00 vs $25,000.00 (limit)",
  "calculated_values": {
    "claim_amount": 12500.0,
    "limit_amount": 25000.0,
    "difference": 12500.0,
    "is_less": true
  },
  "findings": [
    "Verified by calculation: Claim amount ($12,500.00) is within the limit ($25,000.00) (margin: $12,500.00)."
  ]
}
```
If a calculation contradicts the claim, status is deterministically set to `CONTRADICTED` with mathematical proof, preventing LLM arithmetic hallucination. Exact full-sentence text matches are also evaluated deterministically.

## Evidence graph

### `GET /api/evidence/graph?document_id={id}`

Returns `{"nodes": [...], "edges": [...]}`. Repeating `document_id` filters the
graph. Supported node types include `document`, `source_passage`, `entity`, `fact`,
and `claim`. Supported edge types include `CONTAINS`, `MENTIONS`, `ASSERTS`, and
extracted domain relationships (`RELATES_TO`, `HAS_LIMIT`, etc.).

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
