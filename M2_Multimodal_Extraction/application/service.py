"""Extract citeable text and tables while preserving source locations."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from uuid import uuid4

from contracts.common import ArtifactStatus, Confidence, SourceContentType, SourceLocation, ProcessingError
from contracts.extraction import ExtractedTable, ExtractionResult, ExtractionWarning, SourceFragment
from contracts.ingestion import Document, DocumentKind, DocumentVersion, SourceAsset
from contracts.ports import FileStore


@dataclass(frozen=True, slots=True)
class ExtractionService:
    file_store: FileStore

    async def extract(
        self, document: Document, document_version: DocumentVersion, source_asset: SourceAsset
    ) -> ExtractionResult:
        content = await self.file_store.read_bytes(source_asset.storage_locator)
        if document.kind is DocumentKind.TXT:
            return _extract_text(document, document_version, content)
        if document.kind is DocumentKind.CSV:
            return _extract_csv(document, document_version, content)
        return ExtractionResult(
            document_version_id=document_version.document_version_id,
            status=ArtifactStatus.PARTIAL,
            warnings=(
                ExtractionWarning(
                    code="parser_unavailable",
                    message=f"{document.kind.value.upper()} extraction is not enabled in the local runtime.",
                ),
            ),
            errors=(
                ProcessingError(
                    code="extraction_not_configured",
                    message="Install a format-specific parser or configure OCR for this document kind.",
                    retryable=False,
                ),
            ),
        )


def _extract_text(document: Document, version: DocumentVersion, content: bytes) -> ExtractionResult:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return ExtractionResult(
            document_version_id=version.document_version_id,
            status=ArtifactStatus.FAILED,
            errors=(ProcessingError(code="invalid_utf8", message="Text input is not UTF-8 encoded.", retryable=False),),
        )
    fragments = tuple(
        _fragment(document, version, line, index)
        for index, line in enumerate(text.splitlines(), start=1)
        if line.strip()
    )
    return ExtractionResult(
        document_version_id=version.document_version_id,
        status=ArtifactStatus.COMPLETE,
        source_fragments=fragments,
    )


def _extract_csv(document: Document, version: DocumentVersion, content: bytes) -> ExtractionResult:
    try:
        rows = tuple(tuple(cell.strip() for cell in row) for row in csv.reader(io.StringIO(content.decode("utf-8"))))
    except (UnicodeDecodeError, csv.Error) as error:
        return ExtractionResult(
            document_version_id=version.document_version_id,
            status=ArtifactStatus.FAILED,
            errors=(ProcessingError(code="invalid_csv", message=str(error), retryable=False),),
        )
    if not rows:
        return ExtractionResult(document_version_id=version.document_version_id, status=ArtifactStatus.COMPLETE)
    fragment_id = _new_id("source-fragment")
    table = ExtractedTable(source_fragment_id=fragment_id, headers=rows[0], rows=rows[1:])
    fragment = SourceFragment(
        workspace_id=document.workspace_id,
        document_id=document.document_id,
        document_version_id=version.document_version_id,
        source_fragment_id=fragment_id,
        content_type=SourceContentType.TABLE,
        location=SourceLocation(sheet_name="CSV", cell_range=f"A1:{_column_name(max(map(len, rows)))}{len(rows)}"),
        text="\n".join(",".join(row) for row in rows),
    )
    return ExtractionResult(
        document_version_id=version.document_version_id,
        status=ArtifactStatus.COMPLETE,
        source_fragments=(fragment,),
        tables=(table,),
    )


def _fragment(document: Document, version: DocumentVersion, text: str, line_number: int) -> SourceFragment:
    return SourceFragment(
        workspace_id=document.workspace_id,
        document_id=document.document_id,
        document_version_id=version.document_version_id,
        source_fragment_id=_new_id("source-fragment"),
        content_type=SourceContentType.DOCUMENT_TEXT,
        location=SourceLocation(section=f"line {line_number}"),
        text=text,
    )


def _column_name(number: int) -> str:
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result or "A"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4()}"