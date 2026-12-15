# CrossLens AI

CrossLens AI is a local-first PDF evidence workspace. It builds on the original
PyMuPDF/pdfplumber extraction and normalized-document pipeline, then adds a
local HTTP API, persistent SQLite storage, hybrid passage retrieval, Ollama
answer generation, claim-review responses, and a browser UI.

> **Scope and trust:** This is a working local, single-user application: SQLite
> storage, conversation-scoped documents, hybrid retrieval, Ollama chat and claim
> review, and a browser UI. Knowledge extraction is rule-based (amounts, dates,
> policy numbers, obligations, exclusions); it is not a complete ontology and does
> not infer typed relationships such as `SUPPORTS` and `CONTRADICTS`. The
> PostgreSQL/ChromaDB/Neo4j adapters under `crosslens/repositories/` are unused,
> untested design sketches. Model-assisted verification is a review aid, not
> a legal, financial, medical, or insurance decision.

## Architecture

```text
Browser UI (web/)
   │ same-origin JSON / multipart HTTP
   ▼
crosslens.api ── CrossLensService
                    ├── document_builder.py
                    │    ├── pdfExtractor (PyMuPDF + pdfplumber)
                    │    ├── processing.document_normalizer
                    │    └── processing.chunker
                    ├── models.llm_client (Ollama chat + embeddings)
                    └── crosslens.storage (SQLite + FTS5 + stored vectors)
```

### Document and retrieval data flow

1. A PDF is validated and assigned a random document ID. Source files and
   extraction artifacts are stored in per-document directories so two uploads
   with the same filename cannot overwrite each other's extracted pages.
2. The existing builder extracts page text, images, and tables; normalization
   preserves the original page text alongside normalized text; the existing
   chunker writes `chunks.json`.
3. Passage text, page references, metadata, source evidence records, and
   available embeddings are persisted in SQLite. A full-text index is maintained
   with SQLite FTS5. Stored embedding vectors survive restarts.
4. Retrieval combines FTS keyword ranking and cosine similarity over persisted
   vectors, using reciprocal-rank fusion. If the embedding service is down,
   retrieval explicitly reports `keyword_only`; it does not claim semantic
   retrieval succeeded.
5. Chat and claim review send the question/claim and retrieved original passages
   to Ollama. Returned citation IDs are checked against the retrieved set, and
   the API resolves them to filenames, page numbers, and exact stored passage
   text. A response that claims to answer without a valid citation is downgraded
   to insufficient evidence.

The SQLite vector index scans stored vectors in-process. This is appropriate for
a local, small collection but is not an approximate-nearest-neighbor service and
will need a vector extension or dedicated vector database as collections grow.
The source graph currently exposes only `CONTAINS` provenance edges. No
AI-generated entity/claim relationships are represented as verified facts.

## Requirements

- Python 3.13 or newer. The full test suite passes in fresh venvs on 3.13.5 and 3.14.0. Python 3.15 is not supported yet (`onnxruntime`, a `pymupdf` dependency, has no 3.15 wheel)
- The packages listed in `requirements.txt` (pinned: `pymupdf`, `pdfplumber`, `requests`)
- Ollama for generated answers and claim review
- An Ollama chat model (default `qwen3.5:4b`)
- An Ollama embedding model (default `nomic-embed-text`)

PDF ingestion and lexical search work without Ollama. Embeddings are optional at
ingestion time; the document remains searchable via FTS5 if embedding generation
is unavailable. Chat and claim verification require a reachable Ollama chat
model and return an explicit service error when it is unavailable.

## Windows setup

From the project directory:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Install and start Ollama separately. Pull the configured models:

```powershell
ollama pull qwen3.5:4b
ollama pull nomic-embed-text
```

Start the application:

```powershell
python -m crosslens.api
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The server binds to
localhost by default. Keep it local: there is no user authentication or
multi-user authorization layer, and it is not intended to be exposed to a
network or the public internet.

## Configuration

All settings are environment-based; no API keys are required for local Ollama.

| Variable | Default | Description |
|---|---|---|
| `CROSSLENS_DATA_DIR` | `./data` | Uploads, extraction workspaces, and SQLite database directory |
| `CROSSLENS_PROCESSED_DIR` | `./data/processed_documents` | Normalized documents and chunk JSON |
| `CROSSLENS_DATABASE` | `./data/crosslens.sqlite3` | SQLite database path |
| `CROSSLENS_MAX_UPLOAD_BYTES` | `52428800` | Maximum PDF file size (50 MiB) |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama HTTP API |
| `OLLAMA_MODEL` | `qwen3.5:4b` | Chat and JSON generation model |
| `OLLAMA_EMBEDDING_MODEL` | `nomic-embed-text` | Ollama embedding model |
| `OLLAMA_THINK` | `false` for Qwen-family models | Enable Qwen thinking mode for structured output |

Example PowerShell overrides:

```powershell
$env:OLLAMA_BASE_URL = "http://localhost:11434"
$env:OLLAMA_MODEL = "qwen3.5:4b"
$env:OLLAMA_EMBEDDING_MODEL = "nomic-embed-text"
python -m crosslens.api --port 8000
```

Runtime data is created under `data\` on first launch and is intentionally not
part of the source tree.

The application does not load `.env` files automatically. See
`[.env.example](./.env.example)` and [dependency setup](./docs/DEPENDENCY_AND_ENVIRONMENT_SETUP.md)
for environment configuration and verified install status.

## Engineering documentation

- [Architecture and staged migration plan](./docs/ARCHITECTURE.md)
- [Current project status](./docs/PROJECT_STATUS.md)
- [Development log](./docs/DEVELOPMENT_LOG.md)
- [API reference](./docs/API_REFERENCE.md)
- [Dependency and environment setup](./docs/DEPENDENCY_AND_ENVIRONMENT_SETUP.md)

## API

All API responses are JSON except for the original PDF route. Errors use
`{"error":"..."}` and an appropriate HTTP status.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | API/storage status and configured model names |
| `GET` | `/api/documents` | List documents, processing status, and passage counts |
| `POST` | `/api/documents` | Upload `multipart/form-data` PDF under field `file`; process and index it |
| `GET` | `/api/documents/{id}` | Document metadata and extracted page text/tables |
| `GET` | `/api/documents/{id}/file` | Original PDF for source inspection |
| `DELETE` | `/api/documents/{id}` | Remove the document, indexed passages, and managed files |
| `GET` | `/api/search?q=...&document_id=...` | Hybrid or explicit keyword-only passage retrieval |
| `POST` | `/api/chat` | Grounded answer; JSON: `query`, optional `document_ids`, optional `conversation_id` |
| `POST` | `/api/verify` | Claim review; JSON: `claim`, optional `document_ids` |
| `GET` | `/api/evidence/graph` | Document and source-passage provenance graph |

Chat responses include a `conversation_id`, `status`, answer, cited exact
passages, source filename/page, and retrieval mode. Verification outcomes are
`VERIFIED`, `PARTIALLY VERIFIED`, `CONTRADICTED`, `INSUFFICIENT EVIDENCE`, or
`REQUIRES HUMAN REVIEW`. Invalid or absent source references cannot be returned
as citations. The API does not claim that a syntactically valid citation proves
the model's interpretation is correct; review the PDF source.

## Existing pipeline tools

The original scripts remain available:

```powershell
python document_builder.py
python processing\document_normalizer.py
python processing\chunker.py
python processing\document_understanding.py
```

`document_builder.py` still supports the existing test-folder workflow. The
application invokes the same extraction/normalization/chunking functions with
isolated per-document output locations.

## Tests

Run the standard-library test suite (39 tests; they generate small PDFs locally):

```powershell
python -m unittest -v
```

The current tests exercise two-document PDF processing, chunk/embedding
persistence across store instances, hybrid retrieval, chat and verification
citation validation, explicit keyword-only fallback, malformed upload rejection,
and document/file deletion. Model behavior is replaced with a deterministic test
double; the tests do **not** certify the quality of an installed Ollama model.
Separately, a real local Qwen/Ollama workflow successfully ingested a generated
PDF, created embeddings, answered with a page citation, and verified a verbatim
source sentence. The verification response explicitly limits its conclusion to
what the document states.

## Troubleshooting

- **Ollama unavailable:** Start Ollama and verify the configured base URL. PDF
  ingestion and keyword retrieval remain usable; chat/verification return a
  service-unavailable error until the model is reachable.
- **Embedding model missing:** Pull `nomic-embed-text` or set
  `OLLAMA_EMBEDDING_MODEL`. Ingestion logs the problem and stores passages for
  keyword retrieval.
- **No lexical matches:** Search uses tokenized FTS5 terms; try distinctive
  words or inspect extracted page text in the document workspace.
- **PDF rejected:** Only non-empty PDFs with a `%PDF-` signature are accepted;
  encrypted, malformed, or unsupported PDFs may fail during extraction.
- **Port is in use:** Start with `python -m crosslens.api --port 8001`.
- **Reset local application data:** Stop the server, then remove the specific
  `data\` runtime directory only after confirming you no longer need its source
  PDFs and database.

## Roadmap / current gaps

- [x] Reuse and isolate the existing PDF extraction, normalization, and chunking
  pipeline for independent uploads.
- [x] Add durable document, passage, conversation, evidence, and vector storage.
- [x] Add FTS5 + cosine hybrid retrieval and citation-checked Ollama chat/review.
- [x] Add a responsive local UI for library, page inspection, chat, verification,
  and provenance browsing.
- [x] Add end-to-end offline tests for the implemented local workflow.
- [x] Add section-heading detection and structure-aware chunk metadata (rule-based).
- [x] Add rule-based extraction of facts/entities with exact evidence quotes.
- [ ] Add model-assisted claim/entity extraction with quote-level validation and
  persisted typed relationships across documents.
- [x] Add in-process async ingestion jobs with progress reporting
  (`POST /api/documents?async=true`, `/api/jobs`).
- [ ] Add job retry policies and cancellation for large PDFs/model calls.
- [ ] Add authentication/authorization before any non-local deployment.
- [ ] Add model-quality evaluation, a browser-driven UI suite, and performance
  tests against large document collections.
- [ ] Replace the linear vector scan with a production vector index if scale
  warrants it.
