"""Small local adapters that make the development API usable without databases."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from contracts.extraction import ExtractionResult
from contracts.ingestion import Document, DocumentIngestionResult, DocumentVersion, ProcessingJob, SourceAsset


@dataclass(slots=True)
class InMemoryRelationalStore:
    documents: dict[tuple[str, str], Document] = field(default_factory=dict)
    versions: dict[tuple[str, str], list[DocumentVersion]] = field(default_factory=dict)
    jobs: dict[tuple[str, str], ProcessingJob] = field(default_factory=dict)
    idempotency: dict[tuple[str, str], DocumentIngestionResult] = field(default_factory=dict)
    source_assets: dict[tuple[str, str], SourceAsset] = field(default_factory=dict)
    extractions: dict[tuple[str, str], ExtractionResult] = field(default_factory=dict)

    async def create_document(self, document: Document) -> Document:
        self.documents[(document.workspace_id, document.document_id)] = document
        return document

    async def create_document_version(self, document_version: DocumentVersion) -> DocumentVersion:
        key = (document_version.workspace_id, document_version.document_id)
        self.versions.setdefault(key, []).append(document_version)
        return document_version

    async def create_source_asset(self, source_asset):
        return source_asset

    async def create_processing_job(self, job: ProcessingJob) -> ProcessingJob:
        self.jobs[(job.workspace_id, job.job_id)] = job
        return job

    async def get_processing_job(self, workspace_id: str, job_id: str) -> ProcessingJob | None:
        return self.jobs.get((workspace_id, job_id))

    async def update_processing_job(self, job: ProcessingJob) -> ProcessingJob:
        self.jobs[(job.workspace_id, job.job_id)] = job
        return job

    async def get_document(self, workspace_id: str, document_id: str) -> Document | None:
        return self.documents.get((workspace_id, document_id))

    async def get_latest_document_version(self, workspace_id: str, document_id: str) -> DocumentVersion | None:
        versions = self.versions.get((workspace_id, document_id), [])
        return max(versions, key=lambda version: version.version_number, default=None)

    async def get_ingestion_by_idempotency(self, workspace_id: str, idempotency_key: str) -> DocumentIngestionResult | None:
        return self.idempotency.get((workspace_id, idempotency_key))

    async def register_document_ingestion(self, result: DocumentIngestionResult, create_document: bool) -> DocumentIngestionResult:
        if create_document:
            await self.create_document(result.document)
        await self.create_document_version(result.document_version)
        await self.create_processing_job(result.processing_job)
        self.source_assets[(result.document.workspace_id, result.document_version.document_version_id)] = result.source_asset
        self.idempotency[(result.document.workspace_id, result.processing_job.idempotency_key)] = result
        return result

    async def get_ingestion_by_document_version(
        self, workspace_id: str, document_version_id: str
    ) -> DocumentIngestionResult | None:
        return next(
            (
                result
                for result in self.idempotency.values()
                if result.document.workspace_id == workspace_id
                and result.document_version.document_version_id == document_version_id
            ),
            None,
        )

    async def save_extraction(self, result: ExtractionResult) -> ExtractionResult:
        self.extractions[(result.document_version_id, result.schema_version)] = result
        return result

    async def get_extraction(self, document_version_id: str) -> ExtractionResult | None:
        matches = [result for (version_id, _), result in self.extractions.items() if version_id == document_version_id]
        return matches[-1] if matches else None

    async def healthcheck(self) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class LocalFileStore:
    root: Path

    async def write_bytes(self, locator: str, content: bytes, media_type: str) -> str:
        path = self._path(locator)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return str(path)

    async def read_bytes(self, locator: str) -> bytes:
        return self._path(locator).read_bytes()

    async def delete(self, locator: str) -> None:
        path = self._path(locator)
        if path.exists():
            path.unlink()

    def _path(self, locator: str) -> Path:
        root = self.root.resolve()
        path = (root / locator).resolve()
        if path != root and root not in path.parents:
            raise ValueError("storage locator escapes the configured file store root")
        return path