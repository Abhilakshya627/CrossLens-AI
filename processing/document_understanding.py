
import json
import os
import re
import sys

from pathlib import Path
from collections import defaultdict

from models.llm_client import OllamaClient


# ==================================================
# CONFIGURATION
# ==================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_DOCUMENT_DIR = (
    PROJECT_ROOT / "processed_documents" / "test"
)

MODEL_NAME = os.getenv("OLLAMA_MODEL", "qwen3.5:4b")

INPUT_FILE = "chunks.json"

OUTPUT_FILE = "document_knowledge.json"


# ==================================================
# PROMPTS
# ==================================================

CHUNK_SYSTEM_PROMPT = """
You are a document analysis specialist.

Your task is to extract information strictly from
the supplied document passage.

Rules:

1. Never invent information.
2. Do not use external knowledge.
3. Preserve the original meaning.
4. Distinguish facts from claims and interpretations.
5. Extract conditions, obligations, restrictions,
   exceptions, dates, amounts and entities.
6. Identify relationships only when supported.
7. Every factual finding must include an exact
   supporting quotation from the supplied passage.
8. If information is unclear, say so.
9. Do not infer missing information.

Return valid JSON only, following the requested schema.
"""


CHUNK_USER_PROMPT = """
Analyze the following document passage.

DOCUMENT ID:
{document_id}

CHUNK ID:
{chunk_id}

PAGE:
{page_number}

CONTENT TYPE:
{chunk_type}

SOURCE CONTENT:
{content}

Return JSON using this structure:

{{
    "topics": [],

    "facts": [
        {{
            "statement": "",
            "evidence_quote": "",
            "category": ""
        }}
    ],

    "claims": [
        {{
            "statement": "",
            "evidence_quote": ""
        }}
    ],

    "entities": [
        {{
            "name": "",
            "type": "",
            "evidence_quote": ""
        }}
    ],

    "conditions": [
        {{
            "condition": "",
            "evidence_quote": ""
        }}
    ],

    "obligations": [
        {{
            "obligation": "",
            "responsible_party": "",
            "evidence_quote": ""
        }}
    ],

    "relationships": [
        {{
            "subject": "",
            "relation": "",
            "object": "",
            "evidence_quote": ""
        }}
    ],

    "ambiguities": [],

    "summary": ""
}}

For a table, interpret the column names and row
relationships carefully.

If a category has no supported findings, return [].
"""


PAGE_SYSTEM_PROMPT = """
You are a document synthesis specialist.

You receive analyses of multiple passages from the
same page of a document.

Your task is to combine their information without
introducing unsupported facts.

Rules:

1. Preserve important details.
2. Remove duplicate findings.
3. Identify connections between passages.
4. Preserve contradictions instead of resolving
   them without evidence.
5. Every finding must reference existing chunk IDs.
6. Do not invent page content.

Return valid JSON only.
"""


PAGE_USER_PROMPT = """
Create a page-level understanding from these
chunk analyses.

DOCUMENT ID: {document_id}

PAGE NUMBER: {page_number}

CHUNK ANALYSES:

{analyses}

Return JSON:

{{
    "page_number": {page_number},

    "main_topics": [],

    "summary": "",

    "important_facts": [
        {{
            "statement": "",
            "source_chunk_ids": []
        }}
    ],

    "conditions": [
        {{
            "statement": "",
            "source_chunk_ids": []
        }}
    ],

    "entities": [],

    "relationships": [],

    "contradictions_or_ambiguities": [],

    "unresolved_questions": []
}}

Reference only chunk IDs present in the input.
"""


DOCUMENT_SYSTEM_PROMPT = """
You are the central document understanding engine
of CrossLensAI.

You receive structured knowledge from individual
pages of a single document.

Your responsibility is to develop a comprehensive
document-level understanding.

Rules:

1. Use only the supplied page analyses.
2. Do not invent facts or external information.
3. Identify the document's apparent purpose.
4. Identify major topics and entities.
5. Connect related information across pages.
6. Preserve exceptions, contradictions and
   unresolved questions.
7. Do not treat an unsupported inference as fact.
8. Cite the chunk IDs supporting important findings.

Return valid JSON only.
"""


DOCUMENT_USER_PROMPT = """
Build a document-level knowledge profile.

DOCUMENT ID:
{document_id}

DOCUMENT NAME:
{document_name}

PAGE ANALYSES:
{page_analyses}

Return JSON:

{{
    "document_type": "",
    "document_purpose": "",

    "executive_summary": "",

    "main_topics": [],

    "important_entities": [],

    "key_facts": [
        {{
            "statement": "",
            "source_chunk_ids": []
        }}
    ],

    "conditions_and_restrictions": [
        {{
            "statement": "",
            "source_chunk_ids": []
        }}
    ],

    "obligations": [],

    "cross_page_relationships": [
        {{
            "description": "",
            "source_chunk_ids": []
        }}
    ],

    "contradictions": [],

    "missing_information": [],

    "potential_questions": []
}}

Use only the supplied information.
"""


# ==================================================
# JSON HELPERS
# ==================================================

def save_json(data, output_path):

    with open(
        output_path,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            data,
            file,
            indent=4,
            ensure_ascii=False
        )


def load_json(input_path):

    with open(
        input_path,
        "r",
        encoding="utf-8"
    ) as file:

        return json.load(file)


def normalize_for_comparison(text):

    return re.sub(
        r"\s+",
        " ",
        str(text).strip()
    ).casefold()


# ==================================================
# EVIDENCE VALIDATION
# ==================================================

def validate_chunk_evidence(analysis, source_text):

    source_normalized = normalize_for_comparison(
        source_text
    )

    unverified_findings = []

    for category in [
        "facts",
        "claims",
        "entities",
        "conditions",
        "obligations",
        "relationships"
    ]:

        verified_findings = []

        for finding in analysis.get(category, []):

            quote = finding.get("evidence_quote", "")

            quote_normalized = normalize_for_comparison(
                quote
            )

            valid = bool(
                quote_normalized
                and quote_normalized in source_normalized
            )

            finding["evidence_validation"] = "verified_quote" if valid else "unverified_quote"
            if valid:
                verified_findings.append(finding)
            else:
                unverified_findings.append({
                    "category": category,
                    **finding
                })

        analysis[category] = verified_findings

    if unverified_findings:
        analysis["unverified_findings"] = unverified_findings

    return analysis


# ==================================================
# LEVEL 1: CHUNK UNDERSTANDING
# ==================================================

def analyze_chunk(client, chunk):

    prompt = CHUNK_USER_PROMPT.format(

        document_id=chunk["document_id"],

        chunk_id=chunk["chunk_id"],

        page_number=chunk["page_start"],

        chunk_type=chunk["chunk_type"],

        content=chunk["text"]

    )

    analysis = client.generate_json(
        CHUNK_SYSTEM_PROMPT,
        prompt
    )

    analysis["chunk_id"] = chunk["chunk_id"]

    analysis["document_id"] = chunk["document_id"]

    analysis["page_number"] = chunk["page_start"]

    analysis["chunk_type"] = chunk["chunk_type"]

    analysis = validate_chunk_evidence(
        analysis,
        chunk["text"]
    )

    return analysis


# ==================================================
# LEVEL 2: PAGE UNDERSTANDING
# ==================================================

def analyze_page(client, document_id, page_number, analyses):

    supported_analyses = [
        {
            key: value
            for key, value in analysis.items()
            if key != "unverified_findings" and key != "summary"
        }
        for analysis in analyses
    ]

    prompt = PAGE_USER_PROMPT.format(

        document_id=document_id,

        page_number=page_number,

        analyses=json.dumps(
            supported_analyses,
            ensure_ascii=False
        )

    )

    result = client.generate_json(
        PAGE_SYSTEM_PROMPT,
        prompt
    )

    result["page_number"] = page_number

    return result


# ==================================================
# LEVEL 3: DOCUMENT UNDERSTANDING
# ==================================================

def analyze_document(client, document, page_analyses):

    prompt = DOCUMENT_USER_PROMPT.format(

        document_id=document["document_id"],

        document_name=document.get("document_name", ""),

        page_analyses=json.dumps(
            page_analyses,
            ensure_ascii=False
        )

    )

    result = client.generate_json(
        DOCUMENT_SYSTEM_PROMPT,
        prompt
    )

    return result


# ==================================================
# REFERENCE VALIDATION
# ==================================================

def validate_page_references(page_analysis, valid_ids):

    categories = [
        "important_facts",
        "conditions"
    ]

    for category in categories:

        for finding in page_analysis.get(category, []):

            supplied_ids = finding.get(
                "source_chunk_ids", []
            )

            valid_references = [
                chunk_id
                for chunk_id in supplied_ids
                if chunk_id in valid_ids
            ]

            finding["source_chunk_ids"] = valid_references

            finding["reference_validation"] = (
                "verified"
                if valid_references
                else "unverified"
            )

    return page_analysis


def validate_document_references(profile, valid_ids):

    categories = [
        "key_facts",
        "conditions_and_restrictions",
        "cross_page_relationships"
    ]

    for category in categories:

        for finding in profile.get(category, []):

            supplied_ids = finding.get(
                "source_chunk_ids", []
            )

            valid_references = [
                chunk_id
                for chunk_id in supplied_ids
                if chunk_id in valid_ids
            ]

            finding["source_chunk_ids"] = valid_references

            finding["reference_validation"] = (
                "verified"
                if valid_references
                else "unverified"
            )

    return profile


# ==================================================
# MAIN PIPELINE
# ==================================================

def understand_document(document_dir):

    document_dir = Path(document_dir)

    chunks_path = document_dir / INPUT_FILE

    output_path = document_dir / OUTPUT_FILE

    if not chunks_path.exists():

        raise FileNotFoundError(
            f"Missing chunks file: {chunks_path}"
        )

    chunks_data = load_json(chunks_path)

    chunks = chunks_data["chunks"]
    if not chunks:
        raise ValueError(f"No chunks found in {chunks_path}")

    document_id = chunks_data["document_id"]

    document_name = chunks_data.get(
        "document_name",
        document_id
    )

    print("\nCONNECTING TO OLLAMA...")

    client = OllamaClient(model=MODEL_NAME)

    available_models = client.check_connection()

    print("Available models:", available_models)

    print("\nLEVEL 1: CHUNK ANALYSIS")

    chunk_analyses = []

    for index, chunk in enumerate(chunks, start=1):

        print(
            f"Analyzing chunk {index}/{len(chunks)}: "
            f"{chunk['chunk_id']}"
        )

        try:

            analysis = analyze_chunk(client, chunk)

            chunk_analyses.append(analysis)

        except Exception as error:

            print("Chunk analysis failed:", error)

            chunk_analyses.append({

                "chunk_id": chunk["chunk_id"],

                "document_id": document_id,

                "page_number": chunk["page_start"],

                "chunk_type": chunk["chunk_type"],

                "analysis_status": "failed",

                "error": str(error)

            })

        # Save progress after every chunk.
        partial_output = {

            "document_id": document_id,

            "chunk_analyses": chunk_analyses

        }

        save_json(partial_output, output_path)

    successful_chunks = [
        analysis for analysis in chunk_analyses
        if analysis.get("analysis_status") != "failed"
    ]
    if not successful_chunks:
        raise RuntimeError(
            "Chunk analysis failed for every passage; document synthesis was not attempted."
        )

    print("\nLEVEL 2: PAGE SYNTHESIS")

    page_groups = defaultdict(list)

    for analysis in successful_chunks:

        if analysis.get("analysis_status") == "failed":
            continue

        page_groups[analysis["page_number"]].append(
            analysis
        )

    valid_chunk_ids = {
        chunk["chunk_id"] for chunk in chunks
    }

    page_analyses = []

    for page_number, analyses in sorted(
        page_groups.items()
    ):

        print(f"Understanding page {page_number}")

        try:

            result = analyze_page(
                client,
                document_id,
                page_number,
                analyses
            )

            result = validate_page_references(
                result,
                valid_chunk_ids
            )

            page_analyses.append(result)

        except Exception as error:

            print(
                f"Page {page_number} synthesis failed:",
                error
            )

            page_analyses.append({

                "page_number": page_number,

                "analysis_status": "failed",

                "error": str(error)

            })

    print("\nLEVEL 3: DOCUMENT SYNTHESIS")

    document_metadata = {

        "document_id": document_id,

        "document_name": document_name

    }

    successful_pages = [
        page
        for page in page_analyses
        if page.get("analysis_status") != "failed"
    ]

    if not successful_pages:
        raise RuntimeError(
            "Page synthesis failed for every page; document synthesis was not attempted."
        )

    document_profile = analyze_document(
        client,
        document_metadata,
        successful_pages
    )

    document_profile = validate_document_references(
        document_profile,
        valid_chunk_ids
    )

    # ==================================================
    # FINAL OUTPUT
    # ==================================================

    knowledge = {

        "document_id": document_id,

        "document_name": document_name,

        "model_used": MODEL_NAME,

        "processing_method": "hierarchical",

        "processing_statistics": {

            "total_chunks": len(chunks),

            "successful_chunks": sum(
                a.get("analysis_status") != "failed"
                for a in chunk_analyses
            ),

            "failed_chunks": sum(
                a.get("analysis_status") == "failed"
                for a in chunk_analyses
            ),

            "total_pages": len({
                chunk["page_start"] for chunk in chunks
            }),

            "successful_page_analyses": len(
                successful_pages
            )

        },

        "chunk_analyses": chunk_analyses,

        "page_analyses": page_analyses,

        "document_profile": document_profile,

        "analysis_status": (
            "completed"
            if len(successful_chunks) == len(chunks)
            and len(successful_pages) == len(page_analyses)
            else "partial"
        ),

        "processing_errors": [
            {
                "level": "chunk" if item.get("chunk_id") else "page",
                "source_id": item.get("chunk_id", item.get("page_number")),
                "error": item.get("error")
            }
            for item in chunk_analyses + page_analyses
            if item.get("analysis_status") == "failed"
        ]

    }

    save_json(knowledge, output_path)

    print("\nDOCUMENT UNDERSTANDING COMPLETED")

    print("Document:", document_name)

    print("Chunks:", len(chunks))

    print("Pages analyzed:", len(successful_pages))

    print("Output:", output_path)

    return knowledge


# ==================================================
# ENTRY POINT
# ==================================================

if __name__ == "__main__":

    document_dir = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else DEFAULT_DOCUMENT_DIR
    )

    understand_document(document_dir)
