# Development log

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
