# Development log

## 2026-12-15 — documentation reconciliation, pinned dependencies, unused-code labelling

- **Tests:** the suite is **39 tests across 7 modules** (7 `test_api`, 3 `test_conversation_privacy`,
  13 `test_crosslens_workflow`, 8 `test_deterministic_engine`, 2 `test_document_understanding`,
  4 `test_multi_format_and_jobs`, 2 `test_ollama_client`). Earlier entries below that say 17, 22, 35 or 38
  were correct on their own dates; 39 is the current count. `PROJECT_STATUS.md` and `README.md` now agree.
- **Dependencies:** `requirements.txt` pins `pymupdf==2.2`, `pdfplumber==0.11.11`, `requests==2.34.2`.
  `pandas` removed (never imported). `pillow` removed as a direct dependency (not imported by this
  project; `pdfplumber` installs it).
- **Python version:** fresh venvs on Python 3.13.5 and 3.14.0 install `requirements.txt` and pass all 39
  tests. Python 3.15.3 fails at install (`onnxruntime`, required by `pymupdf` 2.2, has no wheel), so the
  earlier "Python 3.15.2 verified" statement is withdrawn. Minimum stated as 3.13 (older versions untested).
- **Unused code:** `crosslens/repositories/{postgres,chromadb,neo4j}.py` are imported by nothing but the
  package `__init__`, have no tests, and were never run against live servers. They are kept and labelled
  as unwired design sketches. `interfaces.py` is used by `crosslens/storage.py`.
- **Corrected claims:** vision default is `qwen3.5:4b` (not LLaVA); README roadmap now marks section
  chunking, rule-based fact extraction and async jobs as done.

## 2026-11-22 — chat-first conversational workspace, strict conversation isolation, and verified 9-stage deletion service

- **Modules affected:** `crosslens/privacy.py`, `crosslens/storage.py`, `crosslens/service.py`,
  `crosslens/api.py`, `crosslens/repositories/interfaces.py`, `web/index.html`, `web/app.js`, `web/styles.css`,
  `tests/test_conversation_privacy.py`, `docs/DATA_PRIVACY_AND_DELETION.md`, and project documentation.
- **Chat-first conversational workspace:**
  - Shifted application entry point from static overview to a conversational consultation workspace (`#view-consult`), mirroring modern enterprise AI consultant experiences (ChatGPT / Claude).
  - Implemented zero auto-ingestion on application startup: no files are processed or indexed on launch or page load; document ingestion occurs only upon explicit user action inside a consultation.
  - Implemented branded visual design system: Ocean Teal (`#087F8C`, deep `#075B66`), Cloud Grey (`#F3F6F7`, borders `#E7ECEE`), Papaya accent (`#FFB36B`), and dark ink (`#172B32`).
  - Added responsive conversation sidebar with real-time search filtering, inline title renaming, document count pills, message counters, and permanent deletion controls.
  - Built chat composer with drag-and-drop dropzone overlay, paperclip file picker, auto-expanding textarea, 8-stage ingestion progress indicator, and purposeful pulsing AI thinking animation.
  - Built slide-out Document Inspector Drawer allowing users to inspect extracted pages, rendered tables, vision AI images, and structured facts by clicking document chips in chat or citations.
- **Strict conversation scoping & zero cross-conversation leakage:**
  - Upgraded SQLite relational schema: added `conversation_id` foreign key with `ON DELETE CASCADE` to `documents` table and indexes.
  - Upgraded `conversations` table with `title` and `status` (`ACTIVE`, `DELETING`).
  - Scoped `Store.search`, `Store.list_documents`, and `CrossLensService.retrieve` strictly to `conversation_id`.
  - Enforced query isolation: retrieval in Conversation A cannot search or cite documents attached to Conversation B. If a conversation has no documents, it immediately returns `([], "none")` without global corpus fallback.
  - Empty consultations respond with clear user guidance requesting document attachments.
- **Deterministic 9-stage deletion protocol:**
  - Implemented `crosslens/privacy.py` (`ConversationDeletionService`) executing an atomic 9-stage deletion protocol:
    1. Transition conversation status to `DELETING`.
    2. Invalidate/lock active sessions to prevent race conditions.
    3. Cancel in-flight background worker jobs via `JobManager`.
    4. Purge vector embeddings from vector store.
    5. Purge graph subgraphs from knowledge graph repository.
    6. Permanently unlink original files (`uploads/`), processed outputs (`processed/`), and intermediate files (`work/`) from physical disk.
    7. Execute cascading database deletion across FTS5 `chunk_search` and SQLite relational tables.
    8. Multi-layer verification validating zero remaining database rows, zero filesystem artifacts, and zero orphan records.
    9. Emit structured, verifiable audit receipt.
  - Added REST endpoint `DELETE /api/conversations/{id}` returning HTTP 200 with the 9-stage deletion audit receipt.
- **Testing & verification:**
  - Created `tests/test_conversation_privacy.py` verifying conversation CRUD and renaming, strict conversation isolation (preventing cross-conversation citation leaks), empty conversation behavior, and the 9-stage deletion protocol with audit receipt.
  - All 38 automated tests across 7 test suites passed cleanly in 12.48s.
  - Executed `python -m compileall` across the entire codebase with zero errors.

## 2026-11-21 — deterministic financial engine, multi-format ingestion, background jobs, and enterprise repository architecture

- **Modules affected:** `crosslens/deterministic_engine.py`, `processing/multi_format.py`,
  `crosslens/jobs.py`, `crosslens/repositories/interfaces.py`, `crosslens/repositories/postgres.py`,
  `crosslens/repositories/chromadb.py`, `crosslens/repositories/neo4j.py`, `crosslens/repositories/__init__.py`,
  `crosslens/service.py`, `crosslens/storage.py`, `crosslens/api.py`, `web/index.html`, `web/app.js`, `web/styles.css`,
  `tests/test_deterministic_engine.py`, `tests/test_multi_format_and_jobs.py`, `tests/test_api.py`.
- **Deterministic financial & insurance logic engine:**
  - Implemented `crosslens/deterministic_engine.py` to prevent LLM arithmetic and date hallucinations.
  - Implemented `verify_line_item_summation` (parts, labor, tax vs invoice total) calculating exact dollar discrepancies.
  - Implemented `verify_deductible_and_limit` computing net after deductible, coinsurance rates, approved payout, and claimant out-of-pocket amounts.
  - Implemented `verify_policy_date_window` validating incident dates against policy inception and expiration periods.
  - Implemented `DeterministicEngine.evaluate` parsing numerical/temporal claims and cross-verifying them against extracted facts, attaching exact formulas and findings to the verification record.
  - Added `deterministic_json` column to `verifications` table in SQLite schema.
- **Multi-format document ingestion & scanned document detection:**
  - Implemented `processing/multi_format.py` supporting ingestion of PDF, TXT, Markdown, CSV, TSV, JSON, and images (.png, .jpg, .jpeg, .webp).
  - Built `build_csv_document` preserving table boundaries, column headers, and row dictionaries without lossy flattening.
  - Added `handle_scanned_pdf_pages` in PyMuPDF: detects empty digital text pages, renders 200 DPI raster images to permanent storage, and marks pages as `is_scanned: True`.
  - Added `ingest_document` method to `CrossLensService` and maintained `ingest_pdf` backward compatibility.
- **Thread-safe background job queue & progress tracking:**
  - Implemented `crosslens/jobs.py` with `JobManager` running worker tasks in a thread pool.
  - Added `GET /api/jobs` and `GET /api/jobs/{id}` endpoints.
  - Added `POST /api/documents?async=true` returning `202 Accepted` with a job record.
  - Progress updates track milestones: 10% (upload/initialization), 25% (content extraction), 45% (hierarchical chunking), 60% (vector embedding), 80% (knowledge extraction), 100% (ready).
- **Target enterprise repository architecture:**
  - Defined formal protocols in `crosslens/repositories/interfaces.py` (`DocumentRepository`, `VectorRepository`, `KnowledgeGraphRepository`, `VerificationRepository`, `ConversationRepository`).
  - Implemented `PostgresStore` with DDL schema and connection pooling in `crosslens/repositories/postgres.py`.
  - Implemented `ChromaVectorStore` adapter in `crosslens/repositories/chromadb.py`.
  - Implemented `Neo4jGraphStore` adapter in `crosslens/repositories/neo4j.py` with Cypher queries.
  - Upgraded SQLite `Store` to formally implement all 5 repository protocols.
- **Enterprise Web UI updates:**
  - Added modal progress bar overlay displaying live percentage and step labels during background ingestion.
  - Added "Deterministic Calculation" card with formula badge, metric grid, and finding bullets in Verification Center.
  - Added "Scanned Page" badge in Document Detail workspace.
  - Enabled multi-format file selection across all upload buttons and dropzones.
- **Testing & verification:**
  - Created `tests/test_deterministic_engine.py` (8 unit tests).
  - Created `tests/test_multi_format_and_jobs.py` (4 unit tests).
  - Expanded `tests/test_api.py` to 7 integration tests.
  - All 35 tests across the 6 test suites passed cleanly. Python `compileall` succeeded across the entire repository.

- **Modules affected:** `crosslens/config.py`, `crosslens/storage.py`, `crosslens/service.py`,
  `crosslens/api.py`, `models/llm_client.py`, `processing/chunker.py`, `web/index.html`,
  `web/app.js`, `web/styles.css`, `tests/test_api.py`, `tests/test_crosslens_workflow.py`,
  and project documentation.
- **Git version control:** Initialized local Git repository, created initial baseline commit,
  and established version tracking.
- **Hierarchical chunking:** Added structural section and heading detection in `processing/chunker.py`
  (numbered sections, formal legal/insurance clause headers, all-caps headings, markdown headers)
  and maintained heading state across page boundaries.
- **Structured knowledge & evidence chaining:**
  - Expanded SQLite schema with `facts`, `claims`, `entities`, `evidence_relations`, and `verifications` tables.
  - Implemented deterministic knowledge extraction in `crosslens.service` for monetary amounts,
    dates/timeframes, policy/claim numbers, obligations, exclusions, and coverage claims.
    All extracted findings retain exact `evidence_quote` citations and validation status.
  - Upgraded evidence explorer to build a multi-layer graph containing `document`,
    `source_passage`, `entity`, `fact`, and `claim` nodes with `CONTAINS`, `MENTIONS`,
    `ASSERTS`, and domain relationship edges.
- **Multimodal vision AI & image serving:**
  - Added binary image serving endpoint: `GET /api/documents/{id}/images/{image_id}`.
  - Preserved extracted images in permanent document directories during ingestion.
  - Added Vision AI analysis in `models/llm_client.py` (`analyze_image`) and API route
    `POST /api/documents/{id}/images/{image_id}/analyze` using Ollama vision models (e.g. LLaVA).
  - Added HTML image cards with interactive "Analyze with Vision AI" modal/inspection in UI.
- **Conversation lifecycle & verification audit trail:**
  - Added conversation listing, inspection, and deletion endpoints (`/api/conversations`).
  - Added verification audit trail persistence and listing endpoint (`/api/verifications`).
  - Added conversation history sidebar and verification history tab in the frontend.
- **UI & Document workspace:**
  - Updated stat cards to display document count, indexed passages, extracted facts, and verifications.
  - Formatted extracted tables into clean HTML `<table>` elements with responsive borders and zebra striping.
  - Added dual-tab workspace: "Pages & Media" vs "Structured Facts & Entities".
- **Tests & Quality Assurance:**
  - Expanded test suite from 17 to 22 automated tests covering conversation lifecycle,
    verification history, knowledge extraction, multi-type graph, and multimodal image handling.
  - All 22 tests pass; Python `compileall` succeeded across the entire workspace.

## 2026-11-21 — local application foundation and environment audit

- **Modules:** `document_builder.py`, `crosslens/`, `models/llm_client.py`,
  `processing/document_understanding.py`, `web/`, `tests/`, `README.md`, and
  project setup documentation.
- **Changes verified:** local PDF ingestion, SQLite/FTS5 persistence, hybrid
  retrieval, citation-validated chat/verification, source-passage graph,
  document lifecycle, and browser UI. The existing normalized document pipeline
  remains the source of PDF text/table/image extraction.
- **Model checks:** Ollama CLI 0.40.16 listed Qwen 3.5 4B and
  `nomic-embed-text:latest`. A local embedding call returned a 768-dimensional
  vector. A Qwen JSON request through `OllamaClient` with `think: false` returned
  valid JSON. A real application smoke flow processed a temporary PDF, embedded
  its passage, returned a cited chat answer, and verified a complete verbatim
  sentence. LLaVA is not installed in the observed model list.
- **Architecture decisions:** retain SQLite for the verified local single-user
  path; document PostgreSQL/ChromaDB/Neo4j as future migrations rather than
  install unneeded services. Keep the API bound to localhost.
- **Tests:** 17 standard-library tests passed, including generated-PDF
  ingestion, cross-document retrieval, persistence, citation validation,
  malformed input, missing model behavior, deletion, and API route checks.
  Python `compileall` passed. Browser smoke checks passed at desktop and
  375px-wide viewports.
- **Unverified:** no real end-to-end chat/verification through the app was
  completed against Ollama. Direct model probes succeeded, but an installed
  model's response quality is not certified. No large-corpus, security,
  concurrency, graph, OCR, or frontend automation suite was run.
- **Environment:** Git and Node were not on PATH and this workspace was not a
  Git repository. The existing runtime `data\` directory was preserved.

## 2026-11-21 — requested clean-start reset

- **Ignore rules:** `.gitignore` now excludes runtime uploads/database files,
  generated extraction/processing directories, virtual environments, and
  Python/test caches.
- **Removed:** 35 explicitly enumerated document-derived files, including the
  stored PDF copy, SQLite database and WAL/SHM files, processed JSON, extracted
  page text/images/tables, and legacy generated outputs.
- **Preserved:** source fixture `testdoc\test.pdf`, application code, tests,
  documentation, and the active `venv\`.
- **Verification:** confirmed `data\`, `extracted_text\`, `extracted_images\`,
  `extracted_tables\`, and `processed_documents\` are absent; 17 tests passed
  after cleanup and Python `compileall` passed.
