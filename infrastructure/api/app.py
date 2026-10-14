"""Health-only FastAPI composition root for the infrastructure foundation."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from contracts.system import HealthResponse
from infrastructure.config import Settings
from infrastructure.container import ApplicationContainer
from M1_Data_Ingestion import IngestionService, create_router
from M1_Data_Ingestion.domain.errors import IngestionError
from M2_Multimodal_Extraction.api.router import create_router as create_extraction_router
from M2_Multimodal_Extraction.application.service import ExtractionService


def create_app(
    *,
    settings: Settings | None = None,
    container: ApplicationContainer | None = None,
) -> FastAPI:
    """Create the HTTP host without exposing any module implementation or datastore."""
    if settings is not None and container is not None:
        raise ValueError("provide settings or container, not both")

    resolved_container = container or ApplicationContainer.create(settings)
    app = FastAPI(title="CrossLens AI", version="0.1.0")
    app.state.container = resolved_container

    if resolved_container.dependencies.relational_store and resolved_container.dependencies.file_store:
        app.include_router(
            create_router(
                IngestionService(
                    relational_store=resolved_container.dependencies.relational_store,
                    file_store=resolved_container.dependencies.file_store,
                    max_upload_bytes=resolved_container.settings.max_upload_bytes,
                )
            )
        )
        app.include_router(
            create_extraction_router(
                resolved_container.dependencies.relational_store,
                ExtractionService(resolved_container.dependencies.file_store),
            )
        )

    @app.exception_handler(IngestionError)
    async def ingestion_error_handler(_, error: IngestionError):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=error.status_code, content={"code": error.code, "detail": str(error)})

    @app.get("/healthz", response_model=HealthResponse, tags=["system"])
    async def healthcheck() -> HealthResponse:
        return HealthResponse(environment=resolved_container.settings.environment)

    frontend_directory = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_directory.is_dir():
        app.mount("/", StaticFiles(directory=frontend_directory, html=True), name="frontend")

    return app

