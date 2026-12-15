import sqlite3
import tempfile
import unittest
from pathlib import Path

from crosslens.storage import Store
from tests.bundle_test_case import BundleApiTestCase


class DocumentRoleTests(BundleApiTestCase):
    def test_role_is_stored_on_upload_and_can_be_changed(self):
        document_id = self.add_document("estimate")
        path = f"/api/documents/{document_id}"
        self.assertEqual(self.send("GET", path)[1]["document"]["role"], "estimate")

        status, result = self.send("PATCH", path, {"role": "photo"})
        self.assertEqual((status, result["document"]["role"]), (200, "photo"))
        self.assertEqual(self.send("GET", path)[1]["document"]["role"], "photo")
        self.assertIsNone(self.send("PATCH", path, {"role": None})[1]["document"]["role"])

    def test_role_is_optional_on_upload(self):
        self.assertIsNone(self.upload()[1]["document"]["role"])
        self.assertIsNone(self.upload("")[1]["document"]["role"])

    def test_invalid_roles_return_400(self):
        for query in ("", "?async=true"):
            status, result = self.upload("invoice", query=query)
            self.assertEqual(status, 400)
            self.assertIn("claim_form", result["error"])
        self.assertEqual(self.service.list_documents(), [])

        path = f"/api/documents/{self.add_document('policy')}"
        for body in ({"role": "invoice"}, {"role": ["policy"]}, {}, {"filename": "x"}):
            with self.subTest(body=body):
                self.assertEqual(self.send("PATCH", path, body)[0], 400)
        self.assertEqual(self.send("GET", path)[1]["document"]["role"], "policy")
        self.assertEqual(self.send("PATCH", "/api/documents/nope", {"role": "photo"})[0], 404)

    def test_attach_rules(self):
        bundle_id = self.add_bundle()
        document_id = self.add_document("photo")
        other = self.service.create_conversation("Other")["id"]

        self.assertEqual(self.attach(bundle_id, self.add_document("photo", other))[0], 400)
        self.assertEqual(self.attach(bundle_id, "nope")[0], 404)
        self.assertEqual(self.attach(bundle_id, None)[0], 400)
        self.assertEqual(self.attach(bundle_id, document_id)[0], 200)
        self.assertEqual(self.attach(bundle_id, document_id)[0], 200)
        self.assertEqual(self.attach(self.add_bundle("Second"), document_id)[0], 400)
        photos = self.service.get_bundle(bundle_id)["documents"]["photo"]
        self.assertEqual([item["id"] for item in photos], [document_id])


class ExistingDatabaseTests(unittest.TestCase):
    def test_old_documents_table_gains_new_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.sqlite3"
            connection = sqlite3.connect(path)
            connection.executescript("""
                CREATE TABLE conversations (
                    id TEXT PRIMARY KEY, title TEXT, status TEXT NOT NULL DEFAULT 'ACTIVE',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE documents (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
                    filename TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 0, error TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                INSERT INTO documents(id, filename, status, created_at, updated_at)
                VALUES ('old', 'old.pdf', 'ready', '2026-01-01', '2026-01-01');
            """)
            connection.close()

            Store(path)
            document = Store(path).get_document("old")
            self.assertEqual(document["filename"], "old.pdf")
            for column in ("role", "bundle_id", "policy_version", "effective_from",
                           "effective_to", "parent_policy_document_id"):
                self.assertIsNone(document[column])


if __name__ == "__main__":
    unittest.main()
