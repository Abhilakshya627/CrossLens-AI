# CrossLens AI architecture

## Current verified architecture

CrossLens currently runs as one local Python process with a chat-first conversational frontend and JSON API:

```text
web/ (Chat-first conversational UI, Ocean Teal visual identity, 8-stage progress, document drawer)
    │ same-origin requests (synchronous or ?async=true)
    ▼
crosslens.api (ThreadingHTTPServer)
    ├── crosslens.jobs.JobManager (background worker pool & progress tracker)
    ▼
crosslens.service
    ├── crosslens.privacy.ConversationDeletionService (9-stage deletion protocol & zero-orphan check)
    ├── processing.multi_format (PDF, TXT, MD, CSV, TSV, JSON, Images, Scanned PDF)
    ├── document_builder.py
    │    ├── pdfExtractor (PyMuPDF and pdfplumber)
    │    ├── processing.document_normalizer
    │    └── processing.chunker (hierarchical section heading tracking)
    ├── crosslens.deterministic_engine (arithmetic, limits, deductibles, dates)
    ├── models.llm_client (Ollama chat, embeddings, and LLaVA vision analysis)
    └── crosslens.repositories (Abstract interfaces)
         ├── crosslens.storage.Store (SQLite, FTS5, embeddings, relational tables)
         ├── crosslens.repositories.postgres.PostgresStore (PostgreSQL enterprise DDL/client)
         ├── crosslens.repositories.chromadb.ChromaVectorStore (ChromaDB vector collection adapter)
         └── crosslens.repositories.neo4j.Neo4jGraphStore (Neo4j Cypher knowledge graph adapter)
```

`CrossLensService.ingest_pdf` validates a PDF signature and size, gives it a
random document ID, extracts it into ID-scoped directories, normalizes and
chunks it, attempts an Ollama embedding batch, then persists passage text and
source metadata. Embedding failure is logged and leaves the document available
for FTS keyword search.

The SQLite database stores document status and metadata, chunks, vector
embeddings, source-passage evidence, structured facts, claims, entities,
evidence relationships, verifications, conversations, and messages. The FTS5
table supports lexical lookup. Hybrid retrieval combines FTS and cosine ranks
with reciprocal-rank fusion; its vector scan is linear and local, not an ANN
index.

Chat and verification retrieve source text first, then ask Ollama to produce a
structured response. Returned evidence IDs are checked against the retrieval
set before citations are formed from stored source text and page metadata.
For claims that exactly match a complete retrieved sentence, a deterministic
text comparison can support a narrow "the document states this" conclusion;
the response explicitly distinguishes that from independent fact validation.
Graph output represents a multi-type evidence network:
`Document -[CONTAINS]-> Source passage -[MENTIONS]-> Entity`
`Source passage -[ASSERTS]-> Fact / Claim`
plus extracted domain relationships (`RELATES_TO`, `HAS_LIMIT`, etc.).

Multimodal image artifacts are extracted and preserved alongside processed
documents, served via `/api/documents/{id}/images/{img}`, and supported by
an on-demand Vision AI pipeline using LLaVA (or configured vision models)
via Ollama.

## Data contracts and identity

- Document IDs are random UUID hex strings.
- Chunk and evidence IDs come from the deterministic chunk IDs under
  the unique document ID (`{doc}_P{page}_C{chunk}`).
- Facts, claims, and entities use structured identifiers (`{doc}_F{n}`, `{doc}_CLM{n}`, `{doc}_ENT{n}`).
- A source passage retains document ID, chunk ID, filename, page start/end,
  chunk type, section heading, original chunk text, and chunk metadata.
- `normalized_document.json` remains the existing on-disk interchange format.
- Upload files and generated data are in the configured data directories, not
  in the source-code package.
- All documents, chunks, and knowledge extractions are strictly scoped to `conversation_id`.
  Cross-conversation retrieval is blocked at the storage and service layer.

## Privacy and verified deletion architecture

- **Conversation Scoping Hierarchy:** `Conversation -> Uploaded Files -> Document Versions -> Chunks -> Embeddings -> Evidence -> Verification Results`.
- **Zero Cross-Conversation Leakage:** Search queries isolate candidates strictly to documents belonging to the calling conversation.
- **9-Stage Deletion Protocol:** Managed centrally by `ConversationDeletionService` in `crosslens/privacy.py`. Purges files from disk (`uploads/`, `processed/`, `work/`), vector embeddings, knowledge graphs, and cascading SQLite foreign keys, verified by post-deletion zero-orphan checks before returning an audit receipt.
- For complete specification, see [docs/DATA_PRIVACY_AND_DELETION.md](file:///c:/Users/NITRO%205/OneDrive/Desktop/CrossLensAI/docs/DATA_PRIVACY_AND_DELETION.md).

## Operational boundaries

- The API binds to `127.0.0.1` by default. It has no authentication and must not
  be exposed to a network.
- Processing runs synchronously in the request thread; a large PDF can occupy
  one worker for a long time.
- SQLite is the sole structured store. It is suitable for the current
  single-user local application, but structured with clean abstractions that
  map directly to PostgreSQL, ChromaDB, and Neo4j.
- Conversations persist and are fully manageable via the conversation lifecycle API
  and UI history sidebar.
- Images and tables are extracted, preserved, rendered in the web workspace, and
  connectable to Ollama vision analysis.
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
