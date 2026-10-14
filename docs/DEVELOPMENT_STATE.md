# CrossLens AI Development State

## Current phase

**Phase 2 in progress.** The shared contract/infrastructure foundation is
implemented, M1 ingestion and the first M2 extraction slice are available for
development use, and a local investor demo path is working.

## Completed work

- Read the repository README and the complete 18-page synopsis
  (`docs/synopsisssss.pdf`).
- Confirmed the repository has no source code, package/dependency manifest,
  test suite, or prior architecture documents.
- Created the architectural memory documents:
  - `docs/ARCHITECTURE.md`
  - `docs/MODULE_MAP.md`
  - `docs/DEVELOPMENT_STATE.md`
- Added versioned Pydantic contracts for ingestion, extraction, normalised
  knowledge, graph, retrieval, verification, reasoning, outcomes, audit, and
  system health.
- Added database-independent storage and provider protocols, environment
  settings, standard-library JSON logging, a health-only FastAPI composition
  root, and Celery bootstrap with no business tasks.
- Added Docker/Compose development definitions, local storage adapters, and M1
  ingestion tests.

## Current implementation state

| Area | Status |
| --- | --- |
| Shared contracts | Implemented as versioned Pydantic DTOs and public protocols |
| Infrastructure/configuration | Implemented; storage/model adapters intentionally deferred |
| M1 Data Ingestion | Local validation, preservation, registration, and idempotent jobs implemented |
| M2 Multimodal Extraction | Initial TXT/CSV extraction slice implemented; PDF/DOCX/XLSX/image parsers and OCR deferred |
| M3-M10 | Not started |
| Frontend | Working local Evidence Desk demo for TXT/CSV source inspection |
| Data stores and local AI | Compose definitions/configuration only; not provisioned or selected |
| Public programmatic interfaces | Contract schemas, storage/provider ports, health and M1 APIs, and Celery factory |

## Architecture decisions recorded

- CrossLens is a modular monolith with a contract/port boundary, initially using
  FastAPI, Celery/Redis, PostgreSQL, Neo4j, ChromaDB, and a configurable local
  AI provider layer.
- The Evidence Graph is an application abstraction. Neo4j and ChromaDB calls
  are confined to infrastructure adapters.
- A `SourceFragment` is the citeable evidence unit; document versions and audit
  history are retained rather than overwritten.
- Evidence status distinguishes supported, contradicted, insufficient evidence,
  partial processing, and provider unavailability. Retrieval and model output
  never establish proof by themselves.
- Insurance remains the first evaluated adapter; generic graph/contracts remain
  domain independent. The synopsis' pgvector option is superseded by ChromaDB
  for vector storage under the current master brief, while PostgreSQL keyword
  search remains optional behind M5.
- Contract invariants reject source-free findings, source-free evidence links,
  unsupported observation-to-fact typing, and insufficient-evidence results
  that do not identify the missing material.
- Phase 1 declares only the needed foundation dependencies. The local Python
  environment already contained FastAPI, Pydantic, Pydantic Settings, Celery,
  Uvicorn, pytest, and HTTPX; the Redis client (`redis 8.1.0`) was added.

## Verification performed

- Repository structure and README inspected.
- Synopsis text extracted and reviewed in full.
- A visual PDF-render attempt was made but the available Poppler renderer failed
  to resolve a path and the bundled Python runtime lacks PyMuPDF. The text
  extraction was successful; no PDF artifact was produced or altered.
- `python -m pytest`: **13 passed**.
- `python -m compileall -q contracts infrastructure`: passed.
- All contract modules import successfully.
- `docker compose --env-file .env.example --profile app config --quiet`:
  passed.
- Docker image build could not run because Docker Desktop's Linux daemon is not
  running on this host. No image or container was created.

## Known limitations and risks

- Production relational, graph, vector, OCR, local-model, and AI-provider
  adapters do not exist yet; development ingestion uses in-memory metadata and
  a local filesystem store.
- Docker live integration cannot be verified until the local Docker daemon is
  started.
- Hardware capability could not be reliably identified by the current probe;
  local model selection awaits a representative workload benchmark.
- Data retention, access control, encryption, reviewed policy/rule ownership,
  and domain-vocabulary governance are not yet specified.
- The integration footprint of four local supporting services needs compose
  profiles and adapter-level testing.
- The architecture documents are proposals, not validated runtime behaviour.

## Demo path and next step

Run `uvicorn infrastructure.api.app:create_app --factory --reload`, open
`http://127.0.0.1:8000/`, click **Load a sample claim**, and upload it. The demo
shows preserved source metadata and line-level evidence fragments. TXT and CSV
are complete; other accepted file types are preserved and reported as partial
until their parser or OCR adapter is configured.

Next, finish focused M2 adapter tests and add the first reviewed knowledge
normalization slice while keeping the demo path stable for the 18 October
investor presentation.

## Pending decisions requiring human input before broad implementation

1. Confirm the intended privacy/retention and authentication posture for source
   materials, especially whether the initial development uses synthetic-only
   claim bundles.
2. Confirm the initial reviewed mock-policy/rule-pack format and responsible
   reviewer/owner.
3. Provide or approve the local deployment hardware target before committing to
   an OCR/VLM/LLM/embedding model stack.
