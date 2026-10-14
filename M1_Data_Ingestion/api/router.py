"""FastAPI routes for the M1 ingestion workflow."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, UploadFile

from contracts.ingestion import (
    DocumentIngestionRequest,
    DocumentIngestionResult,
    DocumentKind,
    ProcessingJob,
)
from M1_Data_Ingestion.application.service import IngestionService
from M1_Data_Ingestion.domain.validation import UploadPayload


def create_router(service: IngestionService) -> APIRouter:
    """Create the ingestion router wired to a concrete service instance."""
    router = APIRouter(prefix="/api/v1", tags=["ingestion"])

    @router.post(
        "/workspaces/{workspace_id}/uploads",
        response_model=DocumentIngestionResult,
    )
    async def ingest_upload(
        workspace_id: str,
        file: UploadFile,
        display_name: str = Form(...),
        declared_kind: DocumentKind = Form(...),
        idempotency_key: str = Form(...),
        existing_document_id: str | None = Form(default=None),
    ) -> DocumentIngestionResult:
        request = DocumentIngestionRequest(
            workspace_id=workspace_id,
            display_name=display_name,
            declared_kind=declared_kind,
            idempotency_key=idempotency_key,
            existing_document_id=existing_document_id,
        )
        payload = UploadPayload(
            file_name=file.filename or display_name,
            content=await file.read(),
        )
        return await service.ingest(request, payload)

    @router.get(
        "/workspaces/{workspace_id}/jobs/{job_id}",
        response_model=ProcessingJob | None,
    )
    async def get_job(workspace_id: str, job_id: str) -> ProcessingJob | None:
        return await service.get_job(workspace_id, job_id)

    return router
