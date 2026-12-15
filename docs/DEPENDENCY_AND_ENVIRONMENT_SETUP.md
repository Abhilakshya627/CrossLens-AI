# Dependency and environment setup

This guide separates dependencies needed by the verified local application
from infrastructure in the long-term architecture. Installation status below
was inspected on **2026-11-21**. It describes this development machine only;
it does not claim that dependencies are installed on another machine.

## Current local application — required now

| Dependency | Purpose | Status observed | Windows setup / verification |
|---|---|---|---|
| Python | Application runtime | Python 3.13 or newer. Tests passed in fresh venvs on 3.13.5 and 3.14.0 (2026-12-15); 3.15 is not supported yet because `onnxruntime` has no 3.15 wheel | Install from [python.org](https://www.python.org/downloads/windows/). Create `.venv` with `py -m venv .venv`; verify `python --version` |
| PyMuPDF (`pymupdf`) | PDF page/text/image extraction | pinned 2.2; real-PDF tests passed | Installed by `python -m pip install -r requirements.txt`; verify `python -c "import pymupdf; print(pymupdf.__doc__)"` |
| pdfplumber | PDF table extraction | pinned 0.11.11; PDF workflow tests passed | Installed by `requirements.txt`; verify `python -c "import pdfplumber; print(pdfplumber.__version__)"` |
| pandas | Not used anywhere in the code | Removed from `requirements.txt` on 2026-12-15 | None |
| Pillow | Not imported by this project; required by pdfplumber | Installed transitively | None; not listed directly |
| requests | Ollama HTTP client | pinned 2.34.2 | Installed by `requirements.txt`; verify `python -c "import requests; print(requests.__version__)"` |
| SQLite with FTS5 | Structured records, full-text index, persisted vectors | Python SQLite FTS5 creation test passed | Bundled with Python; verify with `python -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('create virtual table t using fts5(x)'); print(sqlite3.sqlite_version)"` |
| Browser | Access the static UI | No Node.js frontend build is required; the UI is served by Python | Start `python -m crosslens.api`; open `http://127.0.0.1:8000` |

`requirements.txt` pins the three direct dependencies. Transitive packages
are not locked. Python 3.13.5 and 3.14.0 were verified with fresh venvs; older
versions were not tested, so 3.13 is the stated minimum.

## Ollama and models — required for generated answers

| Dependency | Purpose | Status observed | Setup / verification |
|---|---|---|---|
| Ollama for Windows | Local chat and embedding model serving | CLI 0.40.16 installed; `ollama list` succeeded | Install from [ollama.com/download/windows](https://ollama.com/download/windows); verify `ollama --version` |
| `qwen3.5:4b` | Default chat, structured generation, and verification explanation | Present locally; a real structured JSON request succeeded with `think: false` | `ollama pull qwen3.5:4b`; verify `ollama show qwen3.5:4b` |
| `nomic-embed-text:latest` | Dedicated retrieval embeddings | Present locally; real `/api/embed` returned 768 finite dimensions | `ollama pull nomic-embed-text`; verify `ollama show nomic-embed-text` |
| `qwen3.5:4b` | Vision-language image and photograph analysis | Optional / on-demand; supports vision and is used by `analyze_image` | `ollama pull qwen3.5:4b`; verify `ollama show qwen3.5:4b` |

`OLLAMA_VISION_MODEL=qwen3.5:4b` is the default configured vision model. When an image is analyzed via the API or UI, the application routes the image bytes (base64-encoded) to the configured vision model via Ollama. If the model is not installed, the application reports a descriptive error without crashing.

`OLLAMA_THINK=false` is the default for Qwen-family structured output. A direct
probe with a small generation budget and thinking enabled produced empty visible
content; disabling the thinking channel returned valid JSON. Set
`OLLAMA_THINK=true` only when testing a model/workload that benefits from
thinking output. The client omits the option for non-Qwen models unless supplied
explicitly in code.

The first `/api/tags` HTTP probe timed out at three seconds; a later request
completed, and direct embedding and Qwen JSON generation probes succeeded. This
is evidence that the models and API worked at the time of the longer probes,
not a guarantee the daemon is always available.

A separate real-service workflow also processed a temporary PDF, generated a
stored embedding, returned a Qwen answer with a source-page citation, and
verified a verbatim sentence. This is a smoke test, not a model-quality
benchmark.

## Vision model check (2026-12-15)

- Model: `qwen3.5:4b` (ID `7f3251fa6878`, 4.0 GB), the default `OLLAMA_VISION_MODEL`
- Ollama: 0.40.22 on macOS
- `ollama show qwen3.5:4b`:

```text
  Model
    architecture        qwen3_5
    parameters          4.5B
    context length      262144
    embedding length    2560
    quantization        nvfp4
    requires            0.19.0
    renderer            qwen3.5
    parser              qwen3.5
    template source     renderer_parser

  Capabilities
    completion
    vision
    thinking
        levels     false, true
        default    true
    tools

  Parameters
    min_p               0
    presence_penalty    1.5
    repeat_penalty      1
    temperature         1
    top_k               20
    top_p               0.95

  License
    Apache License
    Version 2.0, January 2004
    ...
```

**Manual check, not part of the unit tests.** One real photo was run through
`POST /api/bundles/{id}/observations` with prompt `photo-observations-v1`. It took
37 seconds and stored five observations:

| Part | Visible | Damage | Model's description |
|---|---|---|---|
| front bumper | yes | yes | cracked and detached from the front of the car |
| headlight assembly | yes | no | |
| front grille | yes | yes | missing and exposed internal components |
| hood | yes | no | |
| front wheel | yes | unclear | possible minor damage but not clearly visible |

Compared by eye, the bumper and grille results are right. The hood is
questionable: the photo shows a gap along its edge that the model did not report.
This is one photo, not a measure of accuracy.

Photo: "Broken car front bumper" by Santeri Viinamäki, CC BY-SA 4.0,
<https://commons.wikimedia.org/wiki/File:Broken_car_front_bumper.jpg>. It is not
stored in this repository.

## Optional developer and deployment tools

| Tool | Purpose | Status observed | Required now? |
|---|---|---|---|
| Git for Windows | Version control/checkpoints | Installed at `C:\Program Files\Git\cmd\git.exe`; local repository initialized and active | Yes; used for project tracking and version checkpoints |
| Node.js | Frontend tooling if a build-based framework is later adopted | `node` was not on PATH | Not required for the current static frontend. Install from [nodejs.org](https://nodejs.org/en/download) only if a frontend toolchain is introduced |
| Docker Desktop | Optional local service orchestration | `docker --version` succeeded (29.9.3); daemon status was not tested | Not required by the current app. Install from [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/) if needed |

## Target architecture candidates — not installed or required now

The master directive proposes PostgreSQL, ChromaDB, and Neo4j. They are not wired
into the current services, and this environment inventory found no `psql` or
`neo4j` CLI and no `psycopg`, `chromadb`, or `neo4j` Python package. **Do not
install these just to start the current application.** Introduce each only with
a migration plan, backups, integration tests, and a clear operational need.

| Candidate | Future purpose | Current status | Official source / eventual verification |
|---|---|---|---|
| PostgreSQL | Multi-user relational records and transactions | Not installed/configured | [PostgreSQL Windows downloads](https://www.postgresql.org/download/windows/); later verify `psql --version` and a connection |
| Psycopg | Python PostgreSQL driver | Not installed | [Psycopg installation](https://www.psycopg.org/install/); later verify import and integration tests |
| ChromaDB | Persistent semantic vector index | Not installed or integrated | [Chroma documentation](https://docs.trychroma.com/); later verify persistence/restart retrieval and Recall@K |
| Neo4j | Typed evidence graph and graph traversal | Not installed or integrated | [Neo4j downloads](https://neo4j.com/download/); later verify driver connectivity and graph provenance tests |
| OCR/Tesseract, OpenCV, DOCX/Excel parsers | Scanned-page, visual, DOCX, and spreadsheet workflows | Not installed; no such ingestion path is currently implemented | Evaluate per format and sample corpus before adding; add test fixtures and cite original page/cell locations |
| FastAPI/ASGI server | Optional typed/production API replacement | Not installed or used | The current API is Python standard library; evaluate only if API growth justifies migration |

Do not install PostgreSQL, ChromaDB, Neo4j, Redis, or a task queue as a bundle.
Each adds configuration, patching, backups, resource use, and failure modes. The
architecture roadmap in `ARCHITECTURE.md` sequences them behind concrete
feature and scale requirements.

## Fresh Windows setup

From the project directory, create an isolated environment and install only
declared Python dependencies:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m unittest -v
```

Install Ollama from the official Windows installer, start it, then fetch the
two currently configured models:

```powershell
ollama pull qwen3.5:4b
ollama pull nomic-embed-text
ollama list
```

Copy `.env.example` as a reference and set the variables in the launching shell.
The application does not auto-load `.env` files and no dotenv dependency is
installed. Example:

```powershell
$env:CROSSLENS_DATA_DIR = ".\data"
$env:CROSSLENS_PROCESSED_DIR = ".\data\processed_documents"
$env:CROSSLENS_DATABASE = ".\data\crosslens.sqlite3"
$env:OLLAMA_BASE_URL = "http://localhost:11434"
$env:OLLAMA_MODEL = "qwen3.5:4b"
$env:OLLAMA_EMBEDDING_MODEL = "nomic-embed-text"
$env:OLLAMA_THINK = "false"
python -m crosslens.api
```

Verify the app at `http://127.0.0.1:8000`. Check Ollama separately with
`ollama list`; the application health route reports configured names and
database counts but does not probe model readiness.

## Dependency changes

Before adding a package, document its role, compatibility, license, resource
requirements, and fallback behavior. Update `requirements.txt`, run the
appropriate install and focused tests, then update this guide. Do not claim a
service or package has been installed unless its version and operational check
were observed.
