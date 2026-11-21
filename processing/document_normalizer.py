
import json
import re

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_DIR = PROJECT_ROOT / "processed_documents"


def normalize_text(text):

    # Remove extraction metadata headers
    lines = text.splitlines()

    cleaned_lines = []

    for line in lines:

        stripped = line.strip()

        if stripped.startswith("Source file:"):
            continue

        if re.match(r"^Page:\s*\d+", stripped):
            continue

        if re.fullmatch(r"[=\-_*]{3,}", stripped):
            continue

        cleaned_lines.append(line)

    text = "\n".join(cleaned_lines)

    # Normalize excessive whitespace
    text = re.sub(r"[ \t]+", " ", text)

    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


def normalize_document(document_path):

    document_path = Path(document_path)

    with open(document_path, "r", encoding="utf-8") as f:
        document = json.load(f)

    empty_pages = []

    for page in document["pages"]:

        original_text = page.get("text", "")

        cleaned_text = normalize_text(original_text)

        # Preserve original extraction
        page["normalized_text"] = cleaned_text

        if not cleaned_text and not page.get("tables"):
            empty_pages.append(page["page_number"])

    document["normalization"] = {

        "status": "completed",

        "empty_pages": empty_pages,

        "total_pages": len(document["pages"])

    }

    output_path = document_path.parent / "normalized_document.json"

    with open(output_path, "w", encoding="utf-8") as f:

        json.dump(
            document,
            f,
            indent=4,
            ensure_ascii=False
        )

    print("\nNormalization completed!")

    print("Pages:", len(document["pages"]))

    print("Empty pages:", empty_pages)

    print("Output:", output_path)

    return document


def normalize_all_documents():
    if not INPUT_DIR.is_dir():
        raise FileNotFoundError(f"Processed documents directory not found: {INPUT_DIR}")

    document_paths = sorted(INPUT_DIR.glob("*/document.json"))
    if not document_paths:
        raise FileNotFoundError(f"No document.json files found in {INPUT_DIR}")

    for document_path in document_paths:
        normalize_document(document_path)


if __name__ == "__main__":
    normalize_all_documents()
