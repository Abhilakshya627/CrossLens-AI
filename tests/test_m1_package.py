from __future__ import annotations

from fastapi import APIRouter

from M1_Data_Ingestion import IngestionService, create_router


class DummyService:
    async def ingest(self, request, payload):
        return {"ok": True}

    async def get_job(self, workspace_id: str, job_id: str):
        return {"workspace_id": workspace_id, "job_id": job_id}


def test_m1_package_exposes_service_and_router() -> None:
    assert IngestionService is not None
    router = create_router(DummyService())
    assert isinstance(router, APIRouter)
    assert router.routes
