from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from infrastructure.api.app import create_app
from infrastructure.config import Settings


def test_health_endpoint_exposes_only_system_status() -> None:
    app = create_app(settings=Settings(environment="test", _env_file=None))

    with TestClient(app) as client:
        response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {
        "schema_version": "v1",
        "service": "crosslens-ai",
        "status": "healthy",
        "environment": "test",
    }


def test_txt_upload_and_extraction_returns_source_fragments(tmp_path: Path) -> None:
    app = create_app(settings=Settings(environment="test", file_store_root=tmp_path, _env_file=None))

    with TestClient(app) as client:
        upload = client.post(
            "/api/v1/workspaces/demo/uploads",
            data={
                "display_name": "Maya Chen claim",
                "declared_kind": "txt",
                "idempotency_key": "maya-chen-demo-1",
            },
            files={"file": ("claim.txt", b"Claimant: Maya Chen\nEstimated repair cost: $2,840\n", "text/plain")},
        )
        assert upload.status_code == 200
        uploaded = upload.json()

        extraction = client.post(
            f"/api/v1/workspaces/demo/documents/{uploaded['document_version']['document_version_id']}/extract"
        )

    assert extraction.status_code == 200
    result = extraction.json()
    assert result["status"] == "complete"
    assert [fragment["location"]["section"] for fragment in result["source_fragments"]] == ["line 1", "line 2"]
    assert result["source_fragments"][1]["text"] == "Estimated repair cost: $2,840"


def test_upload_is_idempotent_for_the_same_workspace_key(tmp_path: Path) -> None:
    app = create_app(settings=Settings(environment="test", file_store_root=tmp_path, _env_file=None))
    payload = {
        "display_name": "Repeated source",
        "declared_kind": "txt",
        "idempotency_key": "same-source-1",
    }

    with TestClient(app) as client:
        first = client.post(
            "/api/v1/workspaces/demo/uploads",
            data=payload,
            files={"file": ("source.txt", b"one line", "text/plain")},
        )
        second = client.post(
            "/api/v1/workspaces/demo/uploads",
            data=payload,
            files={"file": ("source.txt", b"different bytes", "text/plain")},
        )

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()


def test_csv_upload_preserves_a_structured_table(tmp_path: Path) -> None:
    app = create_app(settings=Settings(environment="test", file_store_root=tmp_path, _env_file=None))

    with TestClient(app) as client:
        upload = client.post(
            "/api/v1/workspaces/demo/uploads",
            data={"display_name": "Repair items", "declared_kind": "csv", "idempotency_key": "csv-demo-1"},
            files={"file": ("repair-items.csv", b"item,cost\nbumper,1800\nheadlight,1040\n", "text/csv")},
        )
        version_id = upload.json()["document_version"]["document_version_id"]
        extraction = client.post(f"/api/v1/workspaces/demo/documents/{version_id}/extract")

    result = extraction.json()
    assert result["status"] == "complete"
    assert result["tables"][0]["headers"] == ["item", "cost"]
    assert result["tables"][0]["rows"] == [["bumper", "1800"], ["headlight", "1040"]]


def test_unconfigured_document_kind_is_reported_as_partial(tmp_path: Path) -> None:
    app = create_app(settings=Settings(environment="test", file_store_root=tmp_path, _env_file=None))

    with TestClient(app) as client:
        upload = client.post(
            "/api/v1/workspaces/demo/uploads",
            data={"display_name": "Policy scan", "declared_kind": "pdf", "idempotency_key": "pdf-demo-1"},
            files={"file": ("policy.pdf", b"%PDF-1.7\nnot parsed here", "application/pdf")},
        )
        version_id = upload.json()["document_version"]["document_version_id"]
        extraction = client.post(f"/api/v1/workspaces/demo/documents/{version_id}/extract")

    result = extraction.json()
    assert result["status"] == "partial"
    assert result["warnings"][0]["code"] == "parser_unavailable"

