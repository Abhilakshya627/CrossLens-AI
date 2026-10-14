# CrossLens AI

CrossLens AI is a provenance-aware Evidence Intelligence platform. It preserves
the bounded vehicle-insurance review research prototype while keeping its core
contracts and evidence graph domain independent.

## Current state

The foundation includes shared Pydantic contracts, provider/storage ports,
environment configuration, JSON logging, Celery bootstrap, and local Docker
Compose service definitions. M1 ingestion is available through the local
development API: it validates uploads, preserves original bytes, registers
versioned source metadata, and creates idempotent processing jobs. Document
understanding and production database adapters are not included yet.

Architecture and phase decisions are recorded in:

- `docs/ARCHITECTURE.md`
- `docs/MODULE_MAP.md`
- `docs/DEVELOPMENT_STATE.md`

## Local foundation

Use Python 3.13 or later, then install the declared project dependencies:

```powershell
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
python -m pytest
uvicorn infrastructure.api.app:create_app --factory --reload
```

The health endpoint is available at `GET /healthz`. Uploads use
`POST /api/v1/workspaces/{workspace_id}/uploads`. The API uses an in-memory
metadata store and `./data` file store by default, so it can run without
supporting services. To start the local support services after creating `.env`,
use `docker compose up -d`; start the backend and worker with
`docker compose --profile app up --build`.

When the API is running, open `http://127.0.0.1:8000/` for the Evidence Desk
UI. For a quick presentation, click **Load a sample claim**, then upload it to
see source preservation and line-level evidence fragments end to end. TXT and
CSV extraction is complete. PDF, DOCX, XLSX, and image uploads are preserved
and reported as partial until their parser or OCR adapter is configured.

Never commit `.env`, uploaded source material, local data volumes, or production
credentials.
