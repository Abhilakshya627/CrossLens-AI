import pdfplumber
import csv
import re
from pathlib import Path

def extract_tables(pdf_path, output_folder="extracted_tables"):

    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)
    identifier = re.sub(r"[^\w.-]+", "_", pdf_path.stem).strip("_")

    total_tables = 0

    with pdfplumber.open(pdf_path) as pdf:

        for page_number, page in enumerate(pdf.pages, start=1):

            tables = page.extract_tables()

            for table_index, table in enumerate(tables):

                if not table:
                    continue

                total_tables += 1

                output_path = output_folder / (
                    f"{identifier}_page_{page_number}_table_{table_index + 1}.csv"
                )

                with output_path.open("w", newline="", encoding="utf-8") as csv_file:
                    csv.writer(csv_file).writerows(table)

                print(f"\nExtracted: {output_path}")

    print(f"\nTotal tables extracted: {total_tables}")


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent.parent
    input_dir = project_root / "testdoc"
    pdf_files = sorted(
        path for path in input_dir.rglob("*")
        if path.is_file() and path.suffix.lower() == ".pdf"
    )
    if not pdf_files:
        raise FileNotFoundError(f"No PDF documents found in {input_dir}")

    output_folder = project_root / "extracted_tables"
    for pdf_path in pdf_files:
        extract_tables(pdf_path, output_folder)