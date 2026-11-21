import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from processing.document_understanding import (
    understand_document,
    validate_chunk_evidence
)


class DocumentUnderstandingTests(unittest.TestCase):
    def test_unverified_quotes_are_not_forwarded_as_supported_findings(self):
        analysis = {
            "facts": [
                {
                    "statement": "A supported fact",
                    "evidence_quote": "Premium is due on 1 January."
                },
                {
                    "statement": "An invented fact",
                    "evidence_quote": "Coverage is unlimited."
                }
            ]
        }
        result = validate_chunk_evidence(
            analysis,
            "Premium is due on 1 January."
        )
        self.assertEqual(len(result["facts"]), 1)
        self.assertEqual(result["facts"][0]["evidence_validation"], "verified_quote")
        self.assertEqual(result["unverified_findings"][0]["statement"], "An invented fact")

    def test_all_failed_chunk_analyses_stop_before_document_synthesis(self):
        class OfflineClient:
            def check_connection(self):
                return []

            def generate_json(self, system_prompt, user_prompt):
                raise RuntimeError("Ollama unavailable")

        with tempfile.TemporaryDirectory() as temporary_directory:
            document_dir = Path(temporary_directory)
            (document_dir / "chunks.json").write_text(
                json.dumps({
                    "document_id": "test-doc",
                    "document_name": "test-doc",
                    "chunks": [{
                        "chunk_id": "test-doc_P1_C1",
                        "document_id": "test-doc",
                        "page_start": 1,
                        "chunk_type": "text",
                        "text": "A source passage."
                    }]
                }),
                encoding="utf-8"
            )
            with patch(
                "processing.document_understanding.OllamaClient",
                return_value=OfflineClient()
            ):
                with self.assertRaisesRegex(RuntimeError, "every passage"):
                    understand_document(document_dir)

            partial = json.loads(
                (document_dir / "document_knowledge.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                partial["chunk_analyses"][0]["analysis_status"],
                "failed"
            )


if __name__ == "__main__":
    unittest.main()
