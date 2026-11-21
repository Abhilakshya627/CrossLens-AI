from contextlib import nullcontext
from pathlib import Path
import re
from typing import Optional, Union

import pymupdf


def file_identifier(pdf_path):
    return re.sub(r"[^\w.-]+", "_", Path(pdf_path).stem).strip("_")


def extract_text(
    pdf_path,
    output_folder: Union[str, Path] = "extracted_text",
    *,
    pdf_document: Optional[pymupdf.Document] = None
):
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)

    identifier = file_identifier(pdf_path)
    extracted_text = {}

    document_context = (
        pymupdf.open(str(pdf_path))
        if pdf_document is None
        else nullcontext(pdf_document)
    )
    with document_context as doc:
        for page_number, page in enumerate(doc, start=1):
            text = page.get_text("text")
            extracted_text[f"Page_{page_number}"] = text

            output_path = output_folder / (
                f"{identifier}_page_{page_number}_text.txt"
            )
            with output_path.open("w", encoding="utf-8") as text_file:
                text_file.write(
                    f"Source file: {pdf_path.name}\n"
                    f"Page: {page_number}\n"
                    f"{'=' * 30}\n"
                    f"{text}"
                )

            print(f"Extracted: {output_path}")

    print(f"\nTotal text files extracted: {len(extracted_text)}")
    return extracted_text


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent.parent
    input_dir = project_root / "testdoc"
    pdf_files = sorted(
        path for path in input_dir.rglob("*")
        if path.is_file() and path.suffix.lower() == ".pdf"
    )
    if not pdf_files:
        raise FileNotFoundError(f"No PDF documents found in {input_dir}")

    output_folder = project_root / "extracted_text"
    for pdf_path in pdf_files:
        extract_text(pdf_path, output_folder)