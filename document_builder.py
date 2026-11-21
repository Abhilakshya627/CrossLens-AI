
import json
import csv
import re

from pathlib import Path
from datetime import datetime, timezone

import pymupdf

from pdfExtractor import extract_images, extract_tables, extract_text
from processing.document_normalizer import normalize_document


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent
INPUT_DIR = PROJECT_ROOT / "testdoc"

TEXT_DIR = PROJECT_ROOT / "extracted_text"
IMAGE_DIR = PROJECT_ROOT / "extracted_images"
TABLE_DIR = PROJECT_ROOT / "extracted_tables"

OUTPUT_DIR = PROJECT_ROOT / "processed_documents"

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp",
    ".bmp", ".tif", ".tiff"
}


def document_identifier(pdf_path):
    return re.sub(r"[^\w.-]+", "_", Path(pdf_path).stem).strip("_")


def process_pdf(
    pdf_path,
    *,
    output_root=OUTPUT_DIR,
    work_root=None,
    document_id=None,
    display_name=None
):
    pdf_path = Path(pdf_path).resolve()
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise ValueError("Please select a PDF file.")

    document_name = document_id or document_identifier(pdf_path)
    if work_root is None:
        text_dir, image_dir, table_dir = TEXT_DIR, IMAGE_DIR, TABLE_DIR
    else:
        work_root = Path(work_root)
        text_dir = work_root / "extracted_text"
        image_dir = work_root / "extracted_images"
        table_dir = work_root / "extracted_tables"

    with pymupdf.open(str(pdf_path)) as pdf_document:
        extract_text(
            pdf_path,
            text_dir,
            pdf_document=pdf_document
        )
        extract_images(
            pdf_path,
            image_dir,
            pdf_document=pdf_document
        )

    extract_tables(pdf_path, table_dir)
    document = build_document(
        document_name,
        text_dir=text_dir,
        image_dir=image_dir,
        table_dir=table_dir,
        output_root=output_root,
        display_name=display_name
    )
    normalize_document(
        Path(output_root) / document_name / "document.json"
    )

    return document_name


def process_test_documents():
    if not INPUT_DIR.is_dir():
        raise FileNotFoundError(f"Input directory not found: {INPUT_DIR}")

    pdf_paths = sorted(
        path for path in INPUT_DIR.rglob("*")
        if path.is_file() and path.suffix.lower() == ".pdf"
    )
    if not pdf_paths:
        raise FileNotFoundError(f"No PDF documents found in {INPUT_DIR}")

    failures = []
    for pdf_path in pdf_paths:
        try:
            process_pdf(pdf_path)
        except Exception as exc:
            failures.append((pdf_path, exc))
            print(f"\nFailed to process {pdf_path}: {exc}")

    print(f"\nProcessed {len(pdf_paths) - len(failures)} of {len(pdf_paths)} PDF(s).")
    if failures:
        failed_paths = ", ".join(str(path) for path, _ in failures)
        raise RuntimeError(f"Some PDFs failed to process: {failed_paths}")


# --------------------------------------------------
# HELPER FUNCTIONS
# --------------------------------------------------

def relative_path(file_path):
    """Return a project-relative file path."""

    try:
        return file_path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return file_path.name


def read_text(file_path):
    """Read extracted text safely."""

    return file_path.read_text(encoding="utf-8", errors="replace")


def extract_page_number(filename, document_name, artifact_type):
    """
    Extract page number from filenames such as:
    Attendance_Research_page_2_text.txt
    Attendance_Research_page_2_image_1.jpg
    Attendance_Research_page_3_table_1.csv
    """

    pattern = (
        rf"^{re.escape(document_name)}_page_(\d+)_"
        rf"{artifact_type}"
    )

    match = re.match(pattern, filename)

    return int(match.group(1)) if match else None


# --------------------------------------------------
# TEXT EXTRACTION
# --------------------------------------------------

def collect_text(document_name, text_dir=TEXT_DIR):

    pages = {}

    pattern = re.compile(
        rf"^{re.escape(document_name)}_page_(\d+)_text\.txt$"
    )

    for file_path in Path(text_dir).glob("*.txt"):

        match = pattern.match(file_path.name)

        if not match:
            continue

        page_number = int(match.group(1))

        pages[page_number] = {
            "content": read_text(file_path),
            "source_file": relative_path(file_path)
        }

    return pages


# --------------------------------------------------
# IMAGE EXTRACTION
# --------------------------------------------------

def collect_images(document_name, image_dir=IMAGE_DIR):

    images = {}

    pattern = re.compile(
        rf"^{re.escape(document_name)}_page_(\d+)_image_(\d+)"
    )

    for file_path in Path(image_dir).iterdir():

        if not file_path.is_file():
            continue

        if file_path.suffix.lower() not in IMAGE_EXTENSIONS:
            continue

        match = pattern.match(file_path.name)

        if not match:
            continue

        page_number = int(match.group(1))
        image_number = int(match.group(2))

        images.setdefault(page_number, []).append({
            "image_id": f"IMG_{page_number}_{image_number}",
            "file": relative_path(file_path),
            "format": file_path.suffix.lower().replace(".", "")
        })

    return images


# --------------------------------------------------
# TABLE EXTRACTION
# --------------------------------------------------

def collect_tables(document_name, table_dir=TABLE_DIR):

    tables = {}

    pattern = re.compile(
        rf"^{re.escape(document_name)}_page_(\d+)_table_(\d+)\.csv$"
    )

    for file_path in Path(table_dir).glob("*.csv"):

        match = pattern.match(file_path.name)

        if not match:
            continue

        page_number = int(match.group(1))
        table_number = int(match.group(2))

        with open(
            file_path,
            "r",
            encoding="utf-8-sig",
            newline=""
        ) as csv_file:

            reader = csv.reader(csv_file)

            all_rows = list(reader)

        if not all_rows:
            continue

        headers = all_rows[0]

        rows = []

        for row in all_rows[1:]:

            # Handle rows with inconsistent column counts.
            normalized_row = row[:len(headers)]

            normalized_row += [""] * (
                len(headers) - len(normalized_row)
            )

            rows.append(dict(zip(headers, normalized_row)))

        tables.setdefault(page_number, []).append({

            "table_id": f"TBL_{page_number}_{table_number}",

            "columns": headers,

            "rows": rows,

            "source_file": relative_path(file_path)

        })

    return tables


# --------------------------------------------------
# UNIFIED DOCUMENT BUILDER
# --------------------------------------------------

def build_document(
    document_name,
    *,
    text_dir=TEXT_DIR,
    image_dir=IMAGE_DIR,
    table_dir=TABLE_DIR,
    output_root=OUTPUT_DIR,
    display_name=None
):

    print(f"\nProcessing document: {document_name}")

    text_data = collect_text(document_name, text_dir)
    image_data = collect_images(document_name, image_dir)
    table_data = collect_tables(document_name, table_dir)

    all_page_numbers = sorted(
        set(text_data.keys())
        | set(image_data.keys())
        | set(table_data.keys())
    )

    if not all_page_numbers:
        raise ValueError(
            f"No extracted files found for {document_name}"
        )

    pages = []

    for page_number in all_page_numbers:

        page = {

            "page_number": page_number,

            "text": text_data.get(
                page_number,
                {"content": "", "source_file": None}
            )["content"],

            "text_source": text_data.get(
                page_number,
                {"content": "", "source_file": None}
            )["source_file"],

            "images": image_data.get(page_number, []),

            "tables": table_data.get(page_number, [])

        }

        pages.append(page)

    document = {

        "document_id": re.sub(
            r"[^a-zA-Z0-9_-]",
            "_",
            document_name
        ),

        "document_name": display_name or document_name,

        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),

        "metadata": {

            "total_pages_with_extracted_content": len(pages),

            "text_pages": len(text_data),

            "total_images": sum(
                len(items) for items in image_data.values()
            ),

            "total_tables": sum(
                len(items) for items in table_data.values()
            )

        },

        "pages": pages

    }

    # Save JSON

    output_folder = Path(output_root) / document_name

    output_folder.mkdir(
        parents=True,
        exist_ok=True
    )

    output_file = output_folder / "document.json"

    with open(
        output_file,
        "w",
        encoding="utf-8"
    ) as json_file:

        json.dump(
            document,
            json_file,
            indent=4,
            ensure_ascii=False
        )

    print("\nDocument successfully processed!")

    print(f"Pages: {len(pages)}")
    print(f"Images: {document['metadata']['total_images']}")
    print(f"Tables: {document['metadata']['total_tables']}")

    print(f"\nSaved to: {output_file}")

    return document


# --------------------------------------------------
# MAIN
# --------------------------------------------------

if __name__ == "__main__":
    process_test_documents()
