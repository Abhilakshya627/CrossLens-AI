import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pymupdf

from crosslens.api import CrossLensHandler
from crosslens.config import Settings
from crosslens.service import CrossLensService
from tests.test_api import APIModel


def observation(part, visible=True, damage="yes", description=None, limit=None):
    return {
        "part": part,
        "visible": visible,
        "damage": damage,
        "damage_description": description,
        "visibility_limit": limit
    }


class BundleApiTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.service = CrossLensService(Settings(
            data_dir=root / "data",
            processed_dir=root / "processed",
            database_path=root / "data" / "test.sqlite3",
            ollama_url="http://localhost:11434",
            llm_model="test",
            embedding_model="test",
            max_upload_bytes=1024 * 1024
        ), llm_client=APIModel())
        handler = type("TestBundleHandler", (CrossLensHandler,), {"service": self.service})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.conversation_id = self.service.create_conversation("Claim")["id"]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp_dir.cleanup()

    def send(self, method, path, body=None, content_type="application/json"):
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}{path}",
            data=body,
            headers={"Content-Type": content_type},
            method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def upload(self, role=None, conversation_id=None, query="", text="A policy covers accidental water damage."):
        pdf = pymupdf.open()
        pdf.new_page().insert_text((72, 72), text)
        content = pdf.tobytes()
        pdf.close()
        boundary = "bundle-test-boundary"
        body = b""
        if role is not None:
            body += (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="role"\r\n\r\n'
                f"{role}\r\n"
            ).encode()
        body += (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="file.pdf"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
        conversation_id = conversation_id or self.conversation_id
        return self.send(
            "POST", f"/api/conversations/{conversation_id}/documents{query}", body,
            f"multipart/form-data; boundary={boundary}"
        )

    def add_document(self, role=None, conversation_id=None, **options):
        status, result = self.upload(role, conversation_id, **options)
        self.assertEqual(status, 201, result)
        return result["document"]["id"]

    def add_file(self, bundle_id, role, filename, content):
        document = self.service.ingest_document(
            filename, content, conversation_id=self.conversation_id, role=role
        )
        self.attach(bundle_id, document["id"])
        return document["id"]

    def add_photo(self, bundle_id, filename="photo.png"):
        image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20))
        image.clear_with(120)
        return self.add_file(bundle_id, "photo", filename, image.tobytes("png"))

    def add_claim_form(self, bundle_id, text):
        document_id = self.add_document("claim_form", text=text)
        self.attach(bundle_id, document_id)
        return document_id

    def add_policy(self, bundle_id, text, start="2026-01-01", end="2026-12-31"):
        document_id = self.add_document("policy", text=text)
        self.attach(bundle_id, document_id)
        self.service.update_document_details(
            document_id, {"effective_from": start, "effective_to": end}
        )
        self.service.select_policy(bundle_id, {"selected_policy_document_id": document_id})
        return document_id

    def analyze(self, bundle_id):
        status, result = self.send("POST", f"/api/bundles/{bundle_id}/analyze")
        self.assertEqual(status, 200, result)
        return result

    def observe(self, bundle_id, *replies):
        """Run the photo analysis with fixed model replies, one per photo."""
        outcomes = [
            reply if isinstance(reply, Exception) else {
                "model": "fake-vision",
                "analysis": reply if isinstance(reply, str) else json.dumps(reply)
            }
            for reply in replies
        ]
        with patch.object(
            self.service.llm, "analyze_image", create=True, side_effect=outcomes
        ) as self.vision:
            return self.send("POST", f"/api/bundles/{bundle_id}/observations")

    def add_bundle(self, name="Water damage", conversation_id=None):
        status, result = self.send(
            "POST", f"/api/conversations/{conversation_id or self.conversation_id}/bundles",
            {"name": name}
        )
        self.assertEqual(status, 201, result)
        return result["bundle"]["id"]

    def attach(self, bundle_id, document_id):
        return self.send(
            "POST", f"/api/bundles/{bundle_id}/documents", {"document_id": document_id}
        )
