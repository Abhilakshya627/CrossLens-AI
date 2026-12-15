import json
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer

import pymupdf

from crosslens.api import CrossLensHandler
from crosslens.config import Settings
from crosslens.service import CrossLensService


class MockPrivacyModel:
    def embed(self, texts):
        vectors = []
        for text in texts:
            vector = [0.0] * 32
            for token in re.findall(r"[a-z0-9]+", text.casefold()):
                vector[hash(token) % len(vector)] += 1
            vectors.append(vector)
        return vectors

    def generate_json(self, system_prompt, user_prompt, *, messages=None):
        evidence_ids = re.findall(r"\[([^\]]+)\]\s+[^\n]+— page", user_prompt)
        source_passages = user_prompt.split("Source passages")[1] if "Source passages" in user_prompt else user_prompt
        if "water damage" in user_prompt.casefold() and "water damage" in source_passages.casefold():
            return {
                "answer": f"Verified from evidence: {evidence_ids[0]}",
                "status": "ANSWERED",
                "citation_ids": evidence_ids[:1]
            }
        return {
            "answer": "No supporting evidence found.",
            "status": "INSUFFICIENT EVIDENCE",
            "citation_ids": []
        }


class ConversationPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = Settings(
            data_dir=self.root / "data",
            processed_dir=self.root / "processed",
            database_path=self.root / "data" / "test.sqlite3",
            ollama_url="http://localhost:11434",
            llm_model="test",
            embedding_model="test",
            max_upload_bytes=1024 * 1024
        )
        self.service = CrossLensService(self.settings, llm_client=MockPrivacyModel())
        handler = type(
            "TestPrivacyHandler",
            (CrossLensHandler,),
            {"service": self.service}
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp_dir.cleanup()

    @staticmethod
    def make_pdf(text: str) -> bytes:
        pdf = pymupdf.open()
        pdf.new_page().insert_text((72, 72), text)
        data = pdf.tobytes()
        pdf.close()
        return data

    def request(self, path, *, method="GET", body=None, headers=None):
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            headers=headers or {},
            method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def test_conversation_crud_and_renaming(self):
        # 1. Create conversation with initial title
        body = json.dumps({"title": "Policy Consultation"}).encode("utf-8")
        status, _, resp = self.request(
            "/api/conversations",
            method="POST",
            body=body,
            headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 201)
        conv = json.loads(resp)["conversation"]
        conv_id = conv["id"]
        self.assertEqual(conv["title"], "Policy Consultation")

        # 2. Rename conversation via PATCH
        rename_body = json.dumps({"title": "Updated Policy Review"}).encode("utf-8")
        status, _, resp = self.request(
            f"/api/conversations/{conv_id}",
            method="PATCH",
            body=rename_body,
            headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)
        updated = json.loads(resp)["conversation"]
        self.assertEqual(updated["title"], "Updated Policy Review")

        # 3. Get conversation details
        status, _, resp = self.request(f"/api/conversations/{conv_id}")
        self.assertEqual(status, 200)
        details = json.loads(resp)
        self.assertEqual(details["conversation"]["title"], "Updated Policy Review")
        self.assertEqual(details["messages"], [])
        self.assertEqual(details["documents"], [])

    def test_conversation_isolation_and_empty_state(self):
        # Create Conversation A and Conversation B
        conv_a = self.service.create_conversation("Workspace Alpha")["id"]
        conv_b = self.service.create_conversation("Workspace Beta")["id"]

        # In empty conversation, chatting returns helpful no-documents message
        chat_resp_empty = self.service.chat("What is the deductible?", conversation_id=conv_a)
        self.assertEqual(chat_resp_empty["status"], "INSUFFICIENT EVIDENCE")
        self.assertIn("No documents have been attached", chat_resp_empty["answer"])

        # Upload document A into conversation A
        pdf_a = self.make_pdf("Special coverage: Water damage is indemnified up to $75,000.")
        doc_a = self.service.ingest_pdf("policy_alpha.pdf", pdf_a, conversation_id=conv_a)

        # Upload document B into conversation B
        pdf_b = self.make_pdf("Special coverage: Earthquake tremor loss is indemnified up to $20,000.")
        doc_b = self.service.ingest_pdf("policy_beta.pdf", pdf_b, conversation_id=conv_b)

        # Verify document listing isolation
        docs_a = self.service.list_documents(conversation_id=conv_a)
        docs_b = self.service.list_documents(conversation_id=conv_b)
        self.assertEqual(len(docs_a), 1)
        self.assertEqual(docs_a[0]["id"], doc_a["id"])
        self.assertEqual(len(docs_b), 1)
        self.assertEqual(docs_b[0]["id"], doc_b["id"])

        # Query Conv A about water damage -> Should find doc A
        chat_a = self.service.chat("water damage indemnified", conversation_id=conv_a)
        self.assertEqual(chat_a["status"], "ANSWERED")
        self.assertTrue(any(c["document_id"] == doc_a["id"] for c in chat_a["citations"]))

        # Query Conv B about water damage -> Must NOT find doc A! Cross-conversation leak prohibited!
        chat_b = self.service.chat("water damage indemnified", conversation_id=conv_b)
        self.assertEqual(chat_b["status"], "INSUFFICIENT EVIDENCE")
        self.assertEqual(chat_b["citations"], [])

        # Attempting to query Conv B explicitly targeting doc A must be rejected
        with self.assertRaises(ValueError):
            self.service.retrieve("water damage", conversation_id=conv_b, document_ids=[doc_a["id"]])

    def test_complete_9_stage_deletion_with_audit_receipt(self):
        # Create conversation with 2 documents
        conv_id = self.service.create_conversation("Temporary Analysis")["id"]
        doc1 = self.service.ingest_pdf("doc1.pdf", self.make_pdf("Passage 1 content."), conversation_id=conv_id)
        doc2 = self.service.ingest_pdf("doc2.pdf", self.make_pdf("Passage 2 content."), conversation_id=conv_id)

        # Chat in conversation
        self.service.chat("Passage 1", conversation_id=conv_id)

        # Verify files and DB entries exist
        self.assertTrue((self.settings.processed_dir / doc1["id"]).exists())
        self.assertTrue((self.settings.processed_dir / doc2["id"]).exists())
        self.assertEqual(len(self.service.list_documents(conversation_id=conv_id)), 2)

        # Execute complete 9-stage deletion via API
        status, _, resp = self.request(f"/api/conversations/{conv_id}", method="DELETE")
        self.assertEqual(status, 200)
        data = json.loads(resp)
        self.assertTrue(data["deleted"])
        receipt = data["receipt"]
        self.assertEqual(receipt["status"], "DELETED")
        self.assertEqual(receipt["deleted_documents"], 2)
        self.assertTrue(receipt["verified"])

        # Verify physical disk cleanup
        self.assertFalse((self.settings.processed_dir / doc1["id"]).exists())
        self.assertFalse((self.settings.processed_dir / doc2["id"]).exists())

        # Verify database cleanup
        self.assertFalse(self.service.store.conversation_exists(conv_id))
        self.assertEqual(self.service.list_documents(conversation_id=conv_id), [])

        # Verify FTS index entries removed
        res, _ = self.service.store.search("Passage 1", conversation_id=conv_id)
        self.assertEqual(res, [])
