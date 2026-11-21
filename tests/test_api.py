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


if __name__ == "__main__":
    unittest.main()
