
import json
import re

from pathlib import Path


# ==================================================
# CONFIGURATION
# ==================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent

INPUT_DIR = PROJECT_ROOT / "processed_documents"

CHUNK_SIZE = 2200
CHUNK_OVERLAP = 350
MIN_CHUNK_SIZE = 300


# ==================================================
# TEXT SPLITTING & SECTION DETECTION
# ==================================================

def detect_section_heading(line):
    """
    Detect whether a single line is likely a section or structural heading.
    """
    stripped = line.strip()
    if not stripped or len(stripped) > 100 or len(stripped) < 3:
        return None

    # Markdown headers (# Header)
    match_md = re.match(r"^#{1,4}\s+(.+)$", stripped)
    if match_md:
        return match_md.group(1).strip()

    # Formal section prefixes (Section 1, Article II, etc.)
    if re.match(
        r"^(?:section|article|part|clause|item|chapter|schedule|appendix|exhibit|rule)\s+[0-9a-zivxlc]+[\s.:\-–—].*",
        stripped,
        re.IGNORECASE
    ):
        return stripped

    # Numbered headings like 1.1 Scope of Coverage or 1. Background
    if re.match(r"^[0-9]+(?:\.[0-9]+)*\.?\s+[A-Z][\w\s\-–—,()]{2,80}$", stripped):
        return stripped

    # ALL CAPS headings (e.g. COVERAGE LIMITATIONS, SPECIAL PROVISIONS)
    words = stripped.split()
    if stripped.isupper() and 1 <= len(words) <= 8 and not re.search(r"[.!?:;]$", stripped):
        if not re.match(r"^(?:PAGE\s+\d+|SOURCE\s+FILE:?.*)$", stripped, re.IGNORECASE):
            return stripped

    return None


def extract_leading_heading(segment):
    """
    Check if a text segment begins with a section heading.
    Returns (heading, body_text).
    """
    lines = segment.splitlines()
    for index, line in enumerate(lines[:3]):
        heading = detect_section_heading(line)
        if heading:
            return heading
    return None


def split_into_sentences(text):
    """
    Split text into sentences while retaining
    sentence content.
    """

    sentences = re.split(
        r'(?<=[.!?])\s+(?=[A-Z0-9"\'])',
        text.strip()
    )

    return [s.strip() for s in sentences if s.strip()]


def split_long_sentence(sentence, max_size):
    """
    Handle sentences larger than the chunk limit.
    Prefer splitting at whitespace.
    """

    parts = []

    while len(sentence) > max_size:

        split_at = sentence.rfind(" ", 0, max_size)

        if split_at <= 0:
            split_at = max_size

        parts.append(sentence[:split_at].strip())

        sentence = sentence[split_at:].strip()

    if sentence:
        parts.append(sentence)

    return parts


def create_text_segments(text):
    """
    Preserve paragraphs and sentences.
    """

    paragraphs = re.split(r"\n\s*\n", text.strip())

    segments = []

    for paragraph in paragraphs:

        paragraph = paragraph.strip()

        if not paragraph:
            continue

        if len(paragraph) <= CHUNK_SIZE:
            segments.append(paragraph)
            continue

        sentences = split_into_sentences(paragraph)

        for sentence in sentences:

            if len(sentence) <= CHUNK_SIZE:
                segments.append(sentence)
            else:
                segments.extend(
                    split_long_sentence(sentence, CHUNK_SIZE)
                )

    return segments


# ==================================================
# CHUNK GENERATION
# ==================================================

def create_page_chunks(page, document_id, initial_heading=None):

    page_number = page["page_number"]

    text = (
        page.get("normalized_text")
        or page.get("text", "")
    ).strip()

    if not text:
        return [], initial_heading

    segments = create_text_segments(text)

    chunks = []
    current_segments = []
    current_length = 0
    current_heading = initial_heading
    chunk_heading = initial_heading

    def save_chunk():
        nonlocal chunk_heading
        if not current_segments:
            return

        chunk_text = "\n\n".join(current_segments).strip()

        if len(chunk_text) < MIN_CHUNK_SIZE and chunks:
            previous_chunk = chunks[-1]
            merged_text = f"{previous_chunk['text']}\n\n{chunk_text}"
            if len(merged_text) <= CHUNK_SIZE:
                previous_chunk["text"] = merged_text
                previous_chunk["metadata"]["character_count"] = len(merged_text)
                if not previous_chunk["metadata"].get("section_heading") and chunk_heading:
                    previous_chunk["metadata"]["section_heading"] = chunk_heading
                return

        chunk_id = (
            f"{document_id}_P{page_number}_"
            f"C{len(chunks) + 1}"
        )

        chunks.append({
            "chunk_id": chunk_id,
            "document_id": document_id,
            "chunk_type": "text",
            "page_start": page_number,
            "page_end": page_number,
            "text": chunk_text,
            "metadata": {
                "character_count": len(chunk_text),
                "source_file": page.get("text_source"),
                "section_heading": chunk_heading or current_heading
            }
        })

    for segment in segments:
        detected = extract_leading_heading(segment)
        if detected:
            current_heading = detected
            if not current_segments:
                chunk_heading = detected

        if (
            current_length + len(segment) > CHUNK_SIZE
            and current_segments
        ):
            previous_segments = current_segments.copy()
            save_chunk()

            # Preserve a small amount of previous context.
            overlap_segments = []
            overlap_length = 0

            for old_segment in reversed(previous_segments):
                if overlap_length + len(old_segment) > CHUNK_OVERLAP:
                    break
                overlap_segments.insert(0, old_segment)
                overlap_length += len(old_segment)

            current_segments = overlap_segments
            current_length = sum(len(s) for s in current_segments)
            chunk_heading = current_heading

        current_segments.append(segment)
        current_length += len(segment)
        if chunk_heading is None and current_heading:
            chunk_heading = current_heading

    save_chunk()

    return chunks, current_heading


# ==================================================
# TABLE CHUNKS
# ==================================================

def create_table_chunks(page, document_id, section_heading=None):

    chunks = []

    page_number = page["page_number"]

    for table in page.get("tables", []):

        table_id = table["table_id"]

        table_text = json.dumps(
            {
                "columns": table.get("columns", []),
                "rows": table.get("rows", [])
            },
            ensure_ascii=False,
            indent=2
        )

        chunks.append({

            "chunk_id": f"{document_id}_{table_id}",

            "document_id": document_id,

            "chunk_type": "table",

            "page_start": page_number,

            "page_end": page_number,

            "text": table_text,

            "metadata": {

                "table_id": table_id,

                "source_file": table.get("source_file"),

                "columns": table.get("columns", []),

                "section_heading": section_heading

            }

        })

    return chunks


# ==================================================
# DOCUMENT CHUNKER
# ==================================================

def chunk_document(input_path):

    input_path = Path(input_path)
    if not input_path.is_file():
        raise FileNotFoundError(f"Normalized document not found: {input_path}")

    with open(input_path, "r", encoding="utf-8") as file:
        document = json.load(file)

    document_id = document.get("document_id")
    if not document_id:
        raise ValueError(f"Missing document_id in {input_path}")

    all_chunks = []
    active_heading = None

    for page in document.get("pages", []):

        text_chunks, active_heading = create_page_chunks(
            page,
            document_id,
            initial_heading=active_heading
        )

        table_chunks = create_table_chunks(
            page,
            document_id,
            section_heading=active_heading
        )

        all_chunks.extend(text_chunks)
        all_chunks.extend(table_chunks)

    output = {

        "document_id": document_id,

        "document_name": document.get("document_name"),

        "total_chunks": len(all_chunks),

        "chunking_config": {

            "chunk_size": CHUNK_SIZE,

            "overlap": CHUNK_OVERLAP,

            "minimum_chunk_size": MIN_CHUNK_SIZE

        },

        "chunks": all_chunks

    }

    output_path = input_path.parent / "chunks.json"

    with open(output_path, "w", encoding="utf-8") as file:

        json.dump(
            output,
            file,
            indent=4,
            ensure_ascii=False
        )

    print("\nCHUNKING COMPLETED")

    print("Document:", document_id)

    print("Total chunks:", len(all_chunks))

    print("Text chunks:", sum(
        c["chunk_type"] == "text" for c in all_chunks
    ))

    print("Table chunks:", sum(
        c["chunk_type"] == "table" for c in all_chunks
    ))

    print("Saved:", output_path)

    return output


def chunk_all_documents():
    if not INPUT_DIR.is_dir():
        raise FileNotFoundError(f"Processed documents directory not found: {INPUT_DIR}")

    input_paths = sorted(INPUT_DIR.rglob("normalized_document.json"))
    if not input_paths:
        raise FileNotFoundError(
            f"No normalized_document.json files found in {INPUT_DIR}"
        )

    failures = []
    for input_path in input_paths:
        try:
            chunk_document(input_path)
        except Exception as exc:
            failures.append((input_path, exc))
            print(f"\nFailed to chunk {input_path}: {exc}")

    print(f"\nChunked {len(input_paths) - len(failures)} of {len(input_paths)} document(s).")
    if failures:
        failed_paths = ", ".join(str(path) for path, _ in failures)
        raise RuntimeError(f"Some documents failed to chunk: {failed_paths}")


# ==================================================
# MAIN
# ==================================================

if __name__ == "__main__":
    chunk_all_documents()
