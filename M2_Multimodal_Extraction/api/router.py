"""FastAPI routes for on-demand extraction."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from M2_Multimodal_Extraction.application.service import ExtractionService


def create_router(store, service: ExtractionService) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["extraction"])

    @router.post("/workspaces/{workspace_id}/documents/{document_version_id}/extract")
    async def extract_document(workspace_id: str, document_version_id: str):
        ingestion = await store.get_ingestion_by_document_version(workspace_id, document_version_id)
        if ingestion is None:
            raise HTTPException(status_code=404, detail="document version not found")
        result = await service.extract(ingestion.document, ingestion.document_version, ingestion.source_asset)
        return await store.save_extraction(result)

    @router.get("/workspaces/{workspace_id}/documents/{document_version_id}/extraction")
    async def get_extraction(workspace_id: str, document_version_id: str):
        ingestion = await store.get_ingestion_by_document_version(workspace_id, document_version_id)
        if ingestion is None:
            raise HTTPException(status_code=404, detail="document version not found")
        result = await store.get_extraction(document_version_id)
        if result is None:
            raise HTTPException(status_code=404, detail="extraction has not been requested")
        return result

    return router