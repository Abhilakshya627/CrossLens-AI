from contextlib import nullcontext
from pathlib import Path
import re
from typing import Optional, Union

import pymupdf


def file_identifier(pdf_path):
    return re.sub(r"[^\w.-]+", "_", Path(pdf_path).stem).strip("_")


def extract_images(
    pdf_path,
    output_folder: Union[str, Path] = "extracted_images",
    *,
    pdf_document: Optional[pymupdf.Document] = None
):

    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)

    identifier = file_identifier(pdf_path)
    image_count = 0

    document_context = (
        pymupdf.open(str(pdf_path))
        if pdf_document is None
        else nullcontext(pdf_document)
    )
    with document_context as doc:
        for page_number, page in enumerate(doc, start=1):

            images = page.get_images(full=True)

            for image_index, image in enumerate(images):

                xref = image[0]

                base_image = doc.extract_image(xref)

                image_bytes = base_image["image"]
                image_ext = base_image["ext"]

                image_count += 1

                image_path = output_folder / (
                    f"{identifier}_page_{page_number}_image_{image_index + 1}.{image_ext}"
                )

                with image_path.open("wb") as image_file:
                    image_file.write(image_bytes)

                print(f"Extracted: {image_path}")

    print(f"\nTotal images extracted: {image_count}")


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent.parent
    input_dir = project_root / "testdoc"
    pdf_files = sorted(
        path for path in input_dir.rglob("*")
        if path.is_file() and path.suffix.lower() == ".pdf"
    )
    if not pdf_files:
        raise FileNotFoundError(f"No PDF documents found in {input_dir}")

    output_folder = project_root / "extracted_images"
    for pdf_path in pdf_files:
        extract_images(pdf_path, output_folder)