# CrossLens AI project status

Last inspected: 2026-12-15  
Last local test run: 39 tests passed across 7 test modules, on Python 3.13.5 and 3.14.0 in fresh venvs (details in `DEVELOPMENT_LOG.md`)

## Current architecture

CrossLens AI is an enterprise-grade multimodal document intelligence, consultation, and evidence verification platform:
- **Chat-First Conversational Workspace**: Single-page application defaulting to a clean, modern consultation workspace (ChatGPT/Claude style). Zero auto-ingestion on startup; users attach documents explicitly inside isolated consultations.
- **Strict Conversation Isolation**: All resources (`Conversation -> Uploaded Files -> Document Versions -> Chunks -> Embeddings -> Evidence -> Verification Results`) are strictly scoped to `conversation_id`. Cross-conversation retrieval leakage is completely blocked.
- **Deterministic 9-Stage Deletion Protocol**: Centralized `ConversationDeletionService` executing permanent destruction of disk files, vector embeddings, graph subgraphs, and cascading relational records, with verified post-deletion zero-orphan validation and structured audit receipts.
- **Backend Service Layer**: Python HTTP REST service with synchronous and asynchronous execution modes, thread-safe background job queue (`crosslens/jobs.py`), and multi-format document parser (`processing/multi_format.py`).
- **Deterministic Logic Engine**: Zero-hallucination arithmetic and rule evaluation engine (`crosslens/deterministic_engine.py`) calculating insurance deductibles, policy limits, coinsurance, line-item summations, and temporal coverage windows with mathematical precision.
- **Repository Architecture**: Formal repository protocols (`DocumentRepository`, `VectorRepository`, `KnowledgeGraphRepository`, `VerificationRepository`, `ConversationRepository`) implemented by the local SQLite+FTS5 store. Draft adapters for PostgreSQL, ChromaDB, and Neo4j exist in `crosslens/repositories/` but are unused and untested.
- **Multimodal Intelligence & Vision**: Ollama integration for Qwen (reasoning and, by default, vision inspection), automatic scanned PDF detection and raster image rendering, structured table parsing (CSV/TSV), and permanent media storage.
- **Enterprise Web UI**: Ocean Teal brand identity (`#087F8C`, Cloud Grey `#F3F6F7`, Papaya `#FFB36B`), responsive conversation sidebar with real-time search and renaming, composer with drag-and-drop, 8-stage ingestion progress bar, purposeful AI thinking animation, and slide-out Document Inspector Drawer.

## Verified working

- **Chat-First Application & Conversation Isolation**:
  - Application defaults to `#view-consult` on load with zero auto-ingestion.
  - Documents uploaded with `conversation_id` are strictly isolated to that conversation.
  - Multi-conversation retrieval tests verify that queries in Conversation A cannot cite or retrieve documents in Conversation B.
  - Empty conversation queries return friendly guidance requesting document attachments.
- **Deterministic 9-Stage Deletion Protocol**:
  - `ConversationDeletionService` in `crosslens/privacy.py` executes:
    1. Mark status = `DELETING`.
    2. Prevent concurrent queries/uploads.
    3. Invalidate/cancel active background jobs.
    4. Delete vector embeddings (ChromaDB / SQLite).
    5. Delete graph nodes/edges (Neo4j / SQLite).
    6. Delete original and processed files from disk (`uploads/`, `processed/`, `work/`).
    7. Cascade database deletion (`chunk_search` FTS5 + cascading foreign keys).
    8. Verify zero remaining database records and filesystem artifacts.
    9. Return verifiable audit receipt.
  - Verified by comprehensive integration test in `tests/test_conversation_privacy.py`.
- **Slide-Out Document Inspector Drawer**:
  - Clicking attached document chips in chat header or citation links opens a slide-out drawer displaying extracted text, formatted HTML tables, and extracted images with Vision AI inspection ("Analyze with Vision AI").
- **Deterministic Financial & Insurance Engine**:
  - `parse_monetary_amount` and `parse_date` extract exact figures and ISO/calendar dates.
  - `verify_line_item_summation` calculates exact sums and identifies discrepancies down to the cent.
  - `verify_deductible_and_limit` deterministically computes net after deductible, coinsurance, payable amounts, and out-of-pocket obligations.
  - `verify_policy_date_window` checks incident dates against policy inception and expiration boundaries.
  - `DeterministicEngine.evaluate` evaluates claims comparing numbers, limits, deductibles, dates, and summations, overriding or reinforcing LLM outputs with mathematical proof.
  - Deterministic findings are saved to SQLite `verifications` table (`deterministic_json`) and rendered in UI.
- **Multi-Format Ingestion**:
  - Ingestion of PDF, plain text (`.txt`), Markdown (`.md`), spreadsheets (`.csv`, `.tsv`), structured data (`.json`), and images (`.png`, `.jpg`, `.jpeg`, `.webp`).
  - CSV tables are converted to structured table records (`table_id`, `columns`, `rows`) preserving column headers and rows without lossy flattening.
- **Scanned PDF Fallback**:
  - Detects pages with 0 digital text stream, marks `is_scanned: True`, renders 200 DPI raster images to permanent storage, and flags for Vision AI analysis.
- **Background Job Queue & Progress Tracking**:
  - In-process `JobManager` with thread pool execution.
  - `POST /api/documents?async=true` accepts files, starts background processing, and returns `202 Accepted` with job ID.
  - `GET /api/jobs` and `GET /api/jobs/{id}` provide real-time step and percentage progress (10% to 100%).
  - UI 8-stage progress bar displays live percentage and current milestone.
- **Repository interfaces**:
  - Protocols defined in `crosslens/repositories/interfaces.py` and implemented by the SQLite+FTS5 store (the only backend in use).
  - NOT verified: the PostgreSQL, ChromaDB, and Neo4j adapters (`postgres.py`, `chromadb.py`, `neo4j.py`) are unwired design sketches. No code or test uses them, and they have never run against a live server.
- **Hierarchical Section Chunking**:
  - Numbered sections, clause titles, ALL-CAPS headings, and markdown headers are tracked across chunk boundaries and preserved in chunk metadata.
- **Multimodal AI & Vision Layer**:
  - `analyze_image` in `OllamaClient` using the configured vision model (default `qwen3.5:4b`).
  - Binary image serving via `GET /api/documents/{id}/images/{img}`.
  - Vision analysis via `POST /api/documents/{id}/images/{img}/analyze`.
- **Relational Knowledge Network**:
  - Tables for `facts`, `claims`, `entities`, `evidence_relations`, `verifications`, `conversations`, and `messages`.
  - Deterministic knowledge extraction extracting obligations, exclusions, coverage claims, temporal anchors, and financial values.
  - Multi-node evidence graph (`document`, `source_passage`, `entity`, `fact`, `claim`) with `CONTAINS`, `MENTIONS`, `ASSERTS` edges.
- **Automated Test Suite**:
  - 39 automated tests passing cleanly across 7 test modules: `test_document_understanding.py`, `test_ollama_client.py`, `test_crosslens_workflow.py`, `test_deterministic_engine.py`, `test_multi_format_and_jobs.py`, `test_api.py`, and `test_conversation_privacy.py`.

## Partially implemented / Next Steps

- **Enterprise backends**: `PostgresStore`, `ChromaVectorStore`, and `Neo4jGraphStore` are unused drafts. Using them would require wiring them into the service, adding tests, live servers, and the `psycopg2`, `chromadb`, and `neo4j` drivers.
- **Authentication & Multi-Tenant Access Control**: Planned for future phase; currently operates in single-tenant local workspace mode.
- **Distributed Celery / Redis Queue**: Current background jobs run in-process via `JobManager`; distributed tasks for massive multi-node worker clusters can be connected via Redis/Celery.

## Environment and dependencies

- Python 3.13 or newer (tested on 3.13.5 and 3.14.0; 3.15 not supported yet).
- Pinned in `requirements.txt`: PyMuPDF 2.2, pdfplumber 0.11.11, requests 2.34.2.
- SQLite 3 with FTS5 and WAL mode active.
- Ollama local server with `qwen3.5:4b` (chat and vision) and `nomic-embed-text`.
- 39 automated unit/integration tests verified passing.
