import re
import tempfile
import unittest
from pathlib import Path

import pymupdf

from crosslens.config import Settings
from crosslens.service import CrossLensService
from crosslens.storage import Store


class FakeLLM:
    def embed(self, texts):
        vectors = []
        for text in texts:
            vector = [0.0] * 64
            for token in re.findall(r"[a-z0-9]+", text.casefold()):
                vector[hash(token) % len(vector)] += 1.0
            vectors.append(vector)
        return vectors

    def generate_json(self, system_prompt, user_prompt, *, messages=None):
        passage_ids = re.findall(r"\[([^\]]+)\]\s+[^\n]+— page", user_prompt)
        if not passage_ids:
            passage_ids = re.findall(r"\[([^\]]+)\]\s+", user_prompt)
        passage_ids = list(dict.fromkeys(passage_ids))
        if "evidence analyst" in system_prompt.casefold():
            return {
                "status": "VERIFIED",
                "reasoning": "The provided test passage states the claim directly.",
                "supporting_evidence_ids": passage_ids[:1],
                "contradicting_evidence_ids": [],
                "qualifying_evidence_ids": [],
                "missing_information": []
            }
        return {
            "answer": "The source passages contain the requested coverage information.",
            "status": "ANSWERED",
            "citation_ids": passage_ids[:2]
        }


class CrossLensWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.settings = Settings(
            data_dir=root / "data",
            processed_dir=root / "processed",
            database_path=root / "data" / "crosslens.sqlite3",
            ollama_url="http://localhost:11434",
            llm_model="test-model",
            embedding_model="test-embeddings",
            max_upload_bytes=5 * 1024 * 1024
        )
        self.service = CrossLensService(
            self.settings,
            llm_client=FakeLLM()
        )
        self.documents = []
        self.documents.append(self.upload_pdf(
            "building-policy.pdf",
            "The building insurance policy covers sudden accidental water damage up to $5,000."
        ))
        self.documents.append(self.upload_pdf(
            "deductible-schedule.pdf",
            "For water damage claims, the deductible is $500 per incident."
        ))

    def tearDown(self):
        self.temp_dir.cleanup()

    def create_pdf(self, text):
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_text((72, 72), text)
        content = pdf.tobytes()
        pdf.close()
        return content

    def upload_pdf(self, filename, text):
        return self.service.ingest_pdf(filename, self.create_pdf(text))

    def test_ingestion_retrieval_chat_verification_and_provenance(self):
        self.assertEqual([doc["status"] for doc in self.documents], ["ready", "ready"])
        self.assertEqual([doc["page_count"] for doc in self.documents], [1, 1])
        self.assertGreaterEqual(
            sum(doc["chunk_count"] for doc in self.documents),
            2
        )

        query = "What is the water damage coverage limit and deductible?"
        results, retrieval = self.service.retrieve(query)
        self.assertEqual(retrieval["mode"], "hybrid")
        self.assertEqual(
            {item["document_id"] for item in results[:2]},
            {doc["id"] for doc in self.documents}
        )

        answer = self.service.chat(query)
        self.assertEqual(answer["status"], "ANSWERED")
        self.assertTrue(answer["citations"])
        self.assertTrue(all(item["page_number"] == 1 for item in answer["citations"]))

        verification = self.service.verify(
            "The building policy covers sudden accidental water damage."
        )
        self.assertEqual(verification["status"], "VERIFIED")
        self.assertEqual(len(verification["supporting_evidence"]), 1)
        cited = verification["supporting_evidence"][0]
        self.assertIn("water damage", cited["quote"].casefold())
        self.assertEqual(cited["page_number"], 1)

        graph = self.service.graph()
        self.assertEqual(
            len([node for node in graph["nodes"] if node["type"] == "document"]),
            2
        )
        self.assertTrue(graph["edges"])

    def test_store_reopens_with_persistent_index_and_vectors(self):
        query = "water damage deductible"
        before, _ = self.service.retrieve(query)
        reopened_store = Store(self.settings.database_path)
        self.service.store = reopened_store
        after, mode = self.service.retrieve(query)
        self.assertEqual(mode["mode"], "hybrid")
        self.assertEqual([item["id"] for item in before], [item["id"] for item in after])

    def test_unavailable_embeddings_degrade_explicitly_to_keyword_search(self):
        class NoEmbeddingLLM(FakeLLM):
            def embed(self, texts):
                raise RuntimeError("Embedding service unavailable")

        service = CrossLensService(
            self.settings,
            store=self.service.store,
            llm_client=NoEmbeddingLLM()
        )
        results, metadata = service.retrieve("water damage")
        self.assertTrue(results)
        self.assertEqual(metadata["mode"], "keyword_only")
        self.assertIn("unavailable", metadata["embedding_warning"].casefold())

    def test_rejects_malformed_and_non_pdf_uploads(self):
        with self.assertRaisesRegex(ValueError, "signature"):
            self.service.ingest_pdf("invalid.pdf", b"not a pdf")
        with self.assertRaisesRegex(ValueError, "Only PDF"):
            self.service.ingest_pdf("notes.txt", b"%PDF-1.7")

    def test_duplicate_filenames_remain_isolated_and_missing_ids_are_rejected(self):
        duplicate = self.upload_pdf(
            "building-policy.pdf",
            "A separate document mentions water damage exclusions."
        )
        self.assertNotEqual(duplicate["id"], self.documents[0]["id"])
        self.assertEqual(
            len([doc for doc in self.service.list_documents()
                 if doc["filename"] == "building-policy.pdf"]),
            2
        )
        with self.assertRaisesRegex(ValueError, "Unknown document id"):
            self.service.retrieve("water damage", document_ids=["missing-document"])

    def test_chat_surfaces_unavailable_generation_service(self):
        class NoGenerationLLM(FakeLLM):
            def generate_json(self, system_prompt, user_prompt, *, messages=None):
                raise RuntimeError("Ollama chat model unavailable")

        service = CrossLensService(
            self.settings,
            store=self.service.store,
            llm_client=NoGenerationLLM()
        )
        with self.assertRaisesRegex(RuntimeError, "chat model unavailable"):
            service.chat("What does the policy say about water damage?")

    def test_verbatim_source_statement_is_not_downgraded_by_unreferenced_model_caveat(self):
        class OvercautiousLLM(FakeLLM):
            def generate_json(self, system_prompt, user_prompt, *, messages=None):
                return {
                    "status": "PARTIALLY VERIFIED",
                    "reasoning": "The source appears to be truncated without evidence.",
                    "supporting_evidence_ids": [],
                    "contradicting_evidence_ids": [],
                    "qualifying_evidence_ids": [],
                    "missing_information": ["The policy could be incomplete."]
                }

        service = CrossLensService(
            self.settings,
            store=self.service.store,
            llm_client=OvercautiousLLM()
        )
        claim = (
            "The building insurance policy covers sudden accidental water damage "
            "up to $5,000."
        )
        result = service.verify(claim)
        self.assertEqual(result["status"], "VERIFIED")
        self.assertIn("appears as a sentence", result["reasoning"])
        self.assertNotIn("truncated", result["reasoning"])
        self.assertEqual(len(result["supporting_evidence"]), 1)

    def test_invalid_model_citations_are_not_returned(self):
        class HallucinatingCitationLLM(FakeLLM):
            def generate_json(self, system_prompt, user_prompt, *, messages=None):
                return {
                    "answer": "A test response.",
                    "status": "ANSWERED",
                    "citation_ids": ["invented-source-id"]
                }

        service = CrossLensService(
            self.settings,
            store=self.service.store,
            llm_client=HallucinatingCitationLLM()
        )
        result = service.chat("What does the policy say about water damage?")
        self.assertEqual(result["status"], "INSUFFICIENT EVIDENCE")
        self.assertEqual(result["citations"], [])

    def test_document_deletion_removes_database_and_managed_files(self):
        document = self.documents[0]
        pdf_path = self.service.get_pdf_path(document["id"])
        self.assertTrue(pdf_path.is_file())
        self.assertTrue(self.service.delete_document(document["id"]))
        self.assertFalse(pdf_path.exists())
        self.assertIsNone(self.service.store.get_document(document["id"]))
        results, _ = self.service.retrieve(
            "water damage",
            document_ids=[self.documents[1]["id"]]
        )
        self.assertTrue(all(item["document_id"] == self.documents[1]["id"] for item in results))


if __name__ == "__main__":
    unittest.main()
