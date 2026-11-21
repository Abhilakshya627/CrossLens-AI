# CrossLens AI project status

Last inspected: 2026-11-21  
Last local test run: 17 tests passed (details in `DEVELOPMENT_LOG.md`)

## Current architecture

The current application is a local Python HTTP server, static HTML/CSS/JS UI,
PDF extraction/normalization/chunking pipeline, SQLite+FTS5 persistence with
JSON-serialized embeddings, and Ollama chat/embedding integration.

The intended PostgreSQL + ChromaDB + Neo4j architecture is a future target; none
of those services/drivers is part of the current application. See
`ARCHITECTURE.md` and `DEPENDENCY_AND_ENVIRONMENT_SETUP.md`.

## Verified working

- Existing PyMuPDF/pdfplumber extraction and normalized page output are reused.
- Uploaded PDFs are isolated by generated document IDs; duplicate filenames do
  not overwrite one another.
- Page text, extracted tables/images, chunks, metadata, source passages, and
  original PDFs persist in managed data directories and SQLite.
- SQLite FTS5 keyword retrieval and persisted embedding vectors survive store
  recreation; hybrid retrieval combines lexical and cosine ranks.
- Missing embeddings degrade explicitly to keyword-only retrieval.
- Chat, verification, evidence graph, document lifecycle, and static UI routes
  are connected to real storage and service implementations.
- Citation IDs are validated against retrieval results before returning
  citations.
- Exact full-sentence matches can establish, deterministically, that a source
  states a claim; the API makes clear this is not independent truth validation.
- Hierarchical document understanding records quote validation and stops
  document-level synthesis if every chunk or page failed.
- Ollama CLI 0.40.16 reports local `qwen3.5:4b` and `nomic-embed-text:latest`.
  A real Qwen structured JSON request with thinking disabled and a real
  embedding request both succeeded during local inspection.
- A real-model application smoke workflow processed a PDF, generated embeddings,
  returned an answer with a page citation, and verified a verbatim source
  sentence.
- 17 automated tests passed; the browser smoke check loaded the UI, navigated to
  consultation, and showed no horizontal overflow at a 375px viewport.

## Partially implemented

- RAG uses FTS5 and a local linear cosine scan, not ChromaDB or approximate
  nearest-neighbor indexing.
- Verification relies on LLM interpretation of retrieved source text, with
  citation allow-list validation. It is not a deterministic entailment engine.
- Evidence records currently represent source passages, not validated,
  separately extracted claims/facts/entities.
- Evidence graph currently contains only document-to-source-passage
  `CONTAINS` edges.
- Images and tables are extracted and preserved, but visual analysis,
  OCR/layout, chart interpretation, and structured numerical verification are
  not integrated.
- Processing is synchronous; no durable job queue, cancellation, progress API,
  or retry system exists.
- Conversations persist, but no API endpoint lists/restores conversation
  history in the browser.
- UI was browser-smoke-checked, but no automated browser/E2E framework exists.

## Environment and dependencies

- Python 3.15.2 and project requirements were available in the workspace
  virtual environment.
- Ollama 0.40.16, `qwen3.5:4b`, and `nomic-embed-text:latest` were observed.
- Docker CLI 29.9.3 is available; daemon status was not verified.
- Git, Node.js, `psql`, and `neo4j` were not on PATH at inspection time.
- Python PostgreSQL, ChromaDB, Neo4j, OCR, DOCX, Excel, and pytest packages are
  not installed in the inspected environment.
- Runtime document data was explicitly cleared on 2026-11-21 for a clean-start
  test. The original source fixture `testdoc\test.pdf` remains; the app will
  recreate an empty `data\` store on next startup.

## Known issues and risks

- The local API has no authentication, authorization, rate limiting, or
  multi-user isolation; bind to localhost only.
- Requests for PDF ingestion perform extraction and embedding inline and may
  exceed normal request latency for large documents.
- SQLite vector retrieval has linear scan cost.
- Model output quality and verification accuracy have not been evaluated on a
  representative corpus; the live workflow is only a smoke test.
- Python support range and dependency versions are not pinned.
- Direct model service availability can vary even when the CLI can list models.
- The project directory is not a Git repository and Git was unavailable; no
  source-control checkpoint or diff was available.

## Priorities

1. Add section hierarchy and stable source-location metadata to chunks.
2. Store AI-extracted facts/claims separately from source text and validate
   quotes/references before persistence.
3. Build retrieval/verification evaluation fixtures and measure retrieval
   quality before changing vector infrastructure.
4. Add processing job state/progress/retry/idempotency and protect existing
   runtime data through migration/backup plans.
5. Add structured document and conversation history APIs with pagination.
6. Evaluate PostgreSQL, ChromaDB, and Neo4j incrementally against demonstrated
   concurrency, scale, and graph-query requirements.
7. Add authenticated deployment only after threat model and data-access
   boundaries are established.
8. Add OCR/vision/structured spreadsheet analysis with independently
   testable provenance.
