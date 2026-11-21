# CrossLens AI architecture

## Current verified architecture

CrossLens currently runs as one local Python process with a same-origin static
frontend and JSON API:

```text
web/ (HTML/CSS/JavaScript)
    │ same-origin requests
    ▼
crosslens.api (ThreadingHTTPServer)
    ▼
crosslens.service
    ├── document_builder.py
    │    ├── pdfExtractor (PyMuPDF and pdfplumber)
    │    ├── processing.document_normalizer
    │    └── processing.chunker
    ├── models.llm_client (Ollama chat and embeddings)
    └── crosslens.storage (SQLite, FTS5, persisted embedding JSON)
```

`CrossLensService.ingest_pdf` validates a PDF signature and size, gives it a
random document ID, extracts it into ID-scoped directories, normalizes and
chunks it, attempts an Ollama embedding batch, then persists passage text and
source metadata. Embedding failure is logged and leaves the document available
for FTS keyword search.

The SQLite database stores document status and metadata, chunks, vector
embeddings, source-passage evidence, conversations, and messages. The FTS5
table supports lexical lookup. Hybrid retrieval combines FTS and cosine ranks
with reciprocal-rank fusion; its vector scan is linear and local, not an ANN
index.

Chat and verification retrieve source text first, then ask Ollama to produce a
structured response. Returned evidence IDs are checked against the retrieval
set before citations are formed from stored source text and page metadata.
For claims that exactly match a complete retrieved sentence, a deterministic
text comparison can support a narrow "the document states this" conclusion;
the response explicitly distinguishes that from independent fact validation.
Current graph output represents `Document -[CONTAINS]-> Source passage` only.

## Data contracts and identity

- Document IDs are random UUID hex strings.
- Chunk and evidence IDs come from the existing deterministic chunk IDs under
  the unique document ID.
- A source passage retains document ID, chunk ID, filename, page start/end,
  chunk type, original chunk text, and chunk metadata.
- `normalized_document.json` remains the existing on-disk interchange format.
- Upload files and generated data are in the configured data directories, not
  in the source-code package.

## Operational boundaries

- The API binds to `127.0.0.1` by default. It has no authentication and must not
  be exposed to a network.
- Processing runs synchronously in the request thread; a large PDF can occupy
  one worker for a long time.
- SQLite is the sole structured store. It is suitable for the current
  single-user local application, but not a multi-user enterprise deployment.
- Conversation messages persist, but there is no conversation-list/history API
  for restoring sessions from the browser.
- Images and tables are extracted and preserved in normalized page records;
  no vision model or structured image analysis is currently wired into the
  application.

## Target architecture — staged, not yet implemented

The attached engineering directive identifies PostgreSQL, ChromaDB, and Neo4j
as target services. They are **not current dependencies**. This project has no
installed PostgreSQL server/driver, ChromaDB, or Neo4j driver in the inspected
environment. Installing three additional services before defining migrations,
failure recovery, and synchronization would add operational risk without
improving the verified local workflow.

Recommended incremental sequence:

1. **Structure and source reliability:** add section-heading metadata and
   preserve table/image source references through API responses.
2. **Structured extraction:** persist validated facts, claims, entities, and
   extraction method separately from original quotes; test quote-level
   provenance and malformed model output.
3. **Job lifecycle:** move PDF processing to durable background jobs with
   progress, retry, and idempotent states before moving to heavier stores.
4. **Database migration:** add PostgreSQL and migrations for multi-user
   structured data when users/authorization or concurrent deployment is in
   scope. Preserve the existing SQLite database and provide a tested import.
5. **Vector backend:** evaluate ChromaDB with a retrieval benchmark against
   FTS+SQLite before replacing or supplementing it. Use stable chunk IDs and
   re-embedding/version metadata.
6. **Evidence graph:** add Neo4j only when structured relationship extraction
   and graph traversal are implemented. Use an outbox/reconciliation flow so
   PostgreSQL, ChromaDB, and Neo4j updates are idempotent and recoverable.
7. **Multimodal support:** add OCR/layout and vision model orchestration as
   separately testable services, retaining image/table source provenance and
   reporting model uncertainty.

Each migration needs backup/recovery steps, consistency tests, and explicit
data-retention behavior before any existing user data is transformed.
