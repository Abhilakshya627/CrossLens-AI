"""
Multi-Format Document Builder and Scanned Page Ingestion for CrossLens AI.

Enables CrossLens AI to ingest multimodal documents beyond standard PDFs:
- Plain Text (.txt)
- Markdown (.md)
- Tabular Spreadsheets & Data (.csv, .tsv)
- Structured Data (.json)
- Scanned documents and standalone images (.png, .jpg, .jpeg, .webp)

All formats are converted to the standard CrossLens normalized document representation:
`normalized_document.json` with pages, hierarchical section headings, tables, and images.
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf

from processing.document_normalizer import normalize_document


LOGGER = logging.getLogger(__name__)
SUPPORTED_EXTENSIONS = {
    ".pdf", ".txt", ".md", ".csv", ".tsv", ".json",
    ".png", ".jpg", ".jpeg", ".webp"
}


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def build_text_document(
    file_path: Path,
    output_dir: Path,
    document_id: str,
    display_name: str
) -> Dict[str, Any]:
    """Build normalized document from plain text or markdown."""
    raw_text = file_path.read_text(encoding="utf-8", errors="replace")
    paragraphs = [p.strip() for p in raw_text.split("\n\n") if p.strip()]

    # If document is large, split into logical pages (approx 500 words or 3000 chars per page)
    pages = []
    current_page_text = []
    current_char_count = 0
    page_number = 1

    for para in paragraphs:
        current_page_text.append(para)
        current_char_count += len(para)
        if current_char_count >= 2500:
            full_text = "\n\n".join(current_page_text)
            pages.append({
                "page_number": page_number,
                "text": full_text,
                "normalized_text": full_text,
                "images": [],
                "tables": []
            })
            page_number += 1
            current_page_text = []
            current_char_count = 0

    if current_page_text or not pages:
        full_text = "\n\n".join(current_page_text)
        pages.append({
            "page_number": page_number,
            "text": full_text,
            "normalized_text": full_text,
            "images": [],
            "tables": []
        })

    doc_data = {
        "document_id": document_id,
        "document_name": display_name,
        "created_at": utc_now_iso(),
        "source_type": file_path.suffix.lower().lstrip("."),
        "metadata": {
            "format": file_path.suffix.lower(),
            "character_count": len(raw_text),
            "paragraph_count": len(paragraphs)
        },
        "pages": pages,
        "normalization": {
            "status": "completed",
            "empty_pages": [],
            "total_pages": len(pages)
        }
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    doc_json_path = output_dir / "document.json"
    norm_json_path = output_dir / "normalized_document.json"

    with open(doc_json_path, "w", encoding="utf-8") as f:
        json.dump(doc_data, f, indent=4, ensure_ascii=False)
    with open(norm_json_path, "w", encoding="utf-8") as f:
        json.dump(doc_data, f, indent=4, ensure_ascii=False)

    return doc_data


def build_csv_document(
    file_path: Path,
    output_dir: Path,
    document_id: str,
    display_name: str
) -> Dict[str, Any]:
    """
    Build normalized document from CSV/TSV spreadsheets, preserving
    structured column headers and rows without lossy flattening.
    """
    delimiter = "\t" if file_path.suffix.lower() == ".tsv" else ","
    with open(file_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter)
        all_rows = list(reader)

    if not all_rows:
        headers = []
        rows = []
    else:
        headers = [h.strip() for h in all_rows[0]]
        rows = []
        for r in all_rows[1:]:
            normalized = r[:len(headers)] + [""] * max(0, len(headers) - len(r))
            rows.append(dict(zip(headers, normalized)))

    # Render structured table to markdown representation for full text search
    md_lines = []
    if headers:
        md_lines.append("| " + " | ".join(headers) + " |")
        md_lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
        for row in rows[:100]:  # Up to first 100 rows in primary text
            md_lines.append("| " + " | ".join(str(row.get(h, "")) for h in headers) + " |")

    table_text = "\n".join(md_lines)
    summary_text = (
        f"Tabular document '{display_name}' containing {len(rows)} records across {len(headers)} columns: "
        f"{', '.join(headers)}.\n\n{table_text}"
    )

    table_data = {
        "table_id": "TBL_1_1",
        "columns": headers,
        "rows": rows,
        "source_file": file_path.name
    }

    doc_data = {
        "document_id": document_id,
        "document_name": display_name,
        "created_at": utc_now_iso(),
        "source_type": "csv",
        "metadata": {
            "format": "csv",
            "row_count": len(rows),
            "column_count": len(headers),
            "columns": headers
        },
        "pages": [
            {
                "page_number": 1,
                "text": summary_text,
                "normalized_text": summary_text,
                "images": [],
                "tables": [table_data]
            }
        ],
        "normalization": {
            "status": "completed",
            "empty_pages": [],
            "total_pages": 1
        }
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    doc_json_path = output_dir / "document.json"
    norm_json_path = output_dir / "normalized_document.json"

    with open(doc_json_path, "w", encoding="utf-8") as f:
        json.dump(doc_data, f, indent=4, ensure_ascii=False)
    with open(norm_json_path, "w", encoding="utf-8") as f:
        json.dump(doc_data, f, indent=4, ensure_ascii=False)

    return doc_data


def build_image_document(
    file_path: Path,
    output_dir: Path,
    document_id: str,
    display_name: str,
    vision_ocr_text: Optional[str] = None
) -> Dict[str, Any]:
    """Build normalized document from standalone image (damage photo, scanned receipt, etc.)."""
    images_dir = output_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    dest_image = images_dir / file_path.name
    shutil.copy2(file_path, dest_image)

    ext = file_path.suffix.lower().lstrip(".")
    img_info = {
        "image_id": f"IMG_1_1",
        "file": f"images/{file_path.name}",
        "format": ext
    }

    initial_text = vision_ocr_text or f"Visual media document '{display_name}'. Image file: {file_path.name}."
    doc_data = {
        "document_id": document_id,
        "document_name": display_name,
        "created_at": utc_now_iso(),
        "source_type": "image",
        "metadata": {
            "format": ext,
            "filename": file_path.name,
            "has_visual_media": True
        },
        "pages": [
            {
                "page_number": 1,
                "text": initial_text,
                "normalized_text": initial_text,
                "images": [img_info],
                "tables": []
            }
        ],
        "normalization": {
            "status": "completed",
            "empty_pages": [],
            "total_pages": 1
        }
    }

    doc_json_path = output_dir / "document.json"
    norm_json_path = output_dir / "normalized_document.json"

    with open(doc_json_path, "w", encoding="utf-8") as f:
        json.dump(doc_data, f, indent=4, ensure_ascii=False)
    with open(norm_json_path, "w", encoding="utf-8") as f:
        json.dump(doc_data, f, indent=4, ensure_ascii=False)

    return doc_data


def handle_scanned_pdf_pages(
    pdf_path: Path,
    normalized_doc_path: Path,
    work_images_dir: Path,
    document_id: str
) -> int:
    """
    Detect empty pages in normalized_document.json (scanned pages with 0 digital text),
    render them to raster images in work_images_dir, and register them as scanned pages.
    Returns the count of scanned pages processed.
    """
    if not normalized_doc_path.is_file():
        return 0

    with open(normalized_doc_path, "r", encoding="utf-8") as f:
        doc = json.load(f)

    empty_pages = set(doc.get("normalization", {}).get("empty_pages", []))
    if not empty_pages:
        return 0

    work_images_dir.mkdir(parents=True, exist_ok=True)
    scanned_count = 0

    try:
        with pymupdf.open(str(pdf_path)) as pdf_doc:
            for page in doc.get("pages", []):
                p_num = page.get("page_number")
                if p_num in empty_pages:
                    # Render page to raster image at 200 DPI
                    if 1 <= p_num <= len(pdf_doc):
                        pdf_page = pdf_doc[p_num - 1]
                        pixmap = pdf_page.get_pixmap(dpi=200)
                        img_filename = f"{document_id}_page_{p_num}_scan.png"
                        img_path = work_images_dir / img_filename
                        pixmap.save(str(img_path))

                        # Register image in page
                        page["is_scanned"] = True
                        if not page.get("images"):
                            page["images"] = []
                        page["images"].append({
                            "image_id": f"IMG_{p_num}_scan",
                            "file": f"extracted_images/{img_filename}",
                            "format": "png",
                            "is_page_scan": True
                        })
                        page["normalized_text"] = (
                            f"[Scanned page {p_num}: Visual image rendered. Use Vision AI to extract text.]"
                        )
                        scanned_count += 1

        if scanned_count > 0:
            doc["normalization"]["empty_pages"] = [
                p for p in empty_pages if p not in {pg["page_number"] for pg in doc.get("pages", []) if pg.get("is_scanned")}
            ]
            doc["metadata"] = {
                **doc.get("metadata", {}),
                "scanned_pages": scanned_count
            }
            with open(normalized_doc_path, "w", encoding="utf-8") as f:
                json.dump(doc, f, indent=4, ensure_ascii=False)

    except Exception as exc:
        LOGGER.warning("Could not render scanned PDF pages for %s: %s", document_id, exc)

    return scanned_count
