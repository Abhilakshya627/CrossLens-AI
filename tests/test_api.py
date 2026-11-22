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


class APIModel:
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
        return {
            "answer": "The source contains matching details.",
            "status": "ANSWERED",
            "citation_ids": evidence_ids[:1]
        }


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        settings = Settings(
            data_dir=root / "data",
            processed_dir=root / "processed",
            database_path=root / "data" / "test.sqlite3",
            ollama_url="http://localhost:11434",
            llm_model="test",
            embedding_model="test",
            max_upload_bytes=1024 * 1024
        )
        service = CrossLensService(settings, llm_client=APIModel())
        handler = type(
            "TestCrossLensHandler",
            (CrossLensHandler,),
            {"service": service}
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
    def make_pdf():
        pdf = pymupdf.open()
        pdf.new_page().insert_text((72, 72), "A policy covers accidental water damage.")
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

    def test_static_ui_upload_document_source_and_delete_endpoints(self):
        status, _, page = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Document intelligence", page)

        boundary = "crosslens-test-boundary"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="policy.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode() + self.make_pdf() + f"\r\n--{boundary}--\r\n".encode()
        status, _, response = self.request(
            "/api/documents",
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
        self.assertEqual(status, 201, response.decode("utf-8", errors="replace"))
        document = json.loads(response)["document"]
        document_id = document["id"]
        self.assertEqual(document["status"], "ready")

        status, _, response = self.request(f"/api/documents/{document_id}")
        details = json.loads(response)["document"]
        self.assertEqual(status, 200)
        self.assertEqual(details["pages"][0]["page_number"], 1)

        status, headers, source = self.request(f"/api/documents/{document_id}/file")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/pdf")
        self.assertTrue(source.startswith(b"%PDF-"))

        status, _, response = self.request(f"/api/documents/{document_id}", method="DELETE")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(response)["deleted"])

    def test_invalid_json_body_returns_client_error(self):
        status, _, response = self.request(
            "/api/chat",
            method="POST",
            body=b"{",
            headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)
        self.assertIn(b"valid JSON", response)

    def test_search_requires_a_query(self):
        status, _, response = self.request("/api/search")
        self.assertEqual(status, 400)
        self.assertIn(b"non-empty query", response)

    def test_oversized_pdf_upload_returns_413(self):
        boundary = "crosslens-size-limit"
        content = b"%PDF-" + b"x" * (1024 * 1024 + 1 - len(b"%PDF-"))
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="large.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
        status, _, response = self.request(
            "/api/documents",
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
        self.assertEqual(status, 413, response.decode("utf-8", errors="replace"))

    def test_conversations_api_lifecycle(self):
        # Start a chat to create a conversation
        body = json.dumps({"query": "What is covered?"}).encode("utf-8")
        status, _, response = self.request(
            "/api/chat",
            method="POST",
            body=body,
            headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)
        data = json.loads(response)
        conv_id = data["conversation_id"]
        self.assertTrue(conv_id)

        # List conversations
        status, _, response = self.request("/api/conversations")
        self.assertEqual(status, 200)
        convs = json.loads(response)["conversations"]
        self.assertTrue(any(c["id"] == conv_id for c in convs))

        # Get conversation detail
        status, _, response = self.request(f"/api/conversations/{conv_id}")
        self.assertEqual(status, 200)
        messages = json.loads(response)["messages"]
        self.assertGreaterEqual(len(messages), 2)

        # Delete conversation
        status, _, response = self.request(f"/api/conversations/{conv_id}", method="DELETE")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(response)["deleted"])

    def test_verifications_and_knowledge_api(self):
        # Upload a document first
        boundary = "crosslens-kb-boundary"
        pdf_bytes = self.make_pdf()
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="policy_facts.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode() + pdf_bytes + f"\r\n--{boundary}--\r\n".encode()
        status, _, response = self.request(
            "/api/documents",
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
        self.assertEqual(status, 201)
        doc_id = json.loads(response)["document"]["id"]

        # Check knowledge endpoint
        status, _, response = self.request(f"/api/documents/{doc_id}/knowledge")
        self.assertEqual(status, 200)
        knowledge = json.loads(response)["knowledge"]
        self.assertIn("facts", knowledge)
        self.assertIn("entities", knowledge)

        # Submit verification
        verify_body = json.dumps({
            "claim": "A policy covers accidental water damage.",
            "document_ids": [doc_id]
        }).encode("utf-8")
        status, _, response = self.request(
            "/api/verify",
            method="POST",
            body=verify_body,
            headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)
        v_result = json.loads(response)
        self.assertEqual(v_result["status"], "VERIFIED")

        # Check verifications list endpoint
        status, _, response = self.request("/api/verifications")
        self.assertEqual(status, 200)
        verifications = json.loads(response)["verifications"]
        self.assertTrue(any(v["claim"] == "A policy covers accidental water damage." for v in verifications))

    def test_async_jobs_and_multi_format_api(self):
        # 1. Test async document upload
        boundary = "crosslens-async-boundary"
        pdf_bytes = self.make_pdf()
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="async_policy.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode() + pdf_bytes + f"\r\n--{boundary}--\r\n".encode()

        status, _, response = self.request(
            "/api/documents?async=true",
            method="POST",
            body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
        self.assertEqual(status, 202)
        job_data = json.loads(response)["job"]
        job_id = job_data["id"]
        self.assertEqual(job_data["job_type"], "document_ingestion")

        # 2. Poll job status
        status, _, response = self.request(f"/api/jobs/{job_id}")
        self.assertEqual(status, 200)
        polled_job = json.loads(response)["job"]
        self.assertEqual(polled_job["id"], job_id)

        # 3. List jobs
        status, _, response = self.request("/api/jobs")
        self.assertEqual(status, 200)
        jobs_list = json.loads(response)["jobs"]
        self.assertTrue(any(j["id"] == job_id for j in jobs_list))

        # 4. Upload TXT document
        txt_body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="policy_terms.txt"\r\n'
            "Content-Type: text/plain\r\n\r\n"
            "This policy provides comprehensive coverage for property up to $100,000.\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        status, _, response = self.request(
            "/api/documents",
            method="POST",
            body=txt_body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
        self.assertEqual(status, 201)
        doc = json.loads(response)["document"]
        self.assertEqual(doc["filename"], "policy_terms.txt")


if __name__ == "__main__":
    unittest.main()
