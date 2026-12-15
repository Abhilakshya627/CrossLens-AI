import unittest

from tests.bundle_test_case import BundleApiTestCase


class ClaimBundleTests(BundleApiTestCase):
    def test_create_read_and_list(self):
        path = f"/api/conversations/{self.conversation_id}/bundles"
        status, result = self.send("POST", path, {"name": " Kitchen leak ", "claim_number": "CLM-1"})
        self.assertEqual(status, 201)
        bundle = result["bundle"]
        self.assertEqual(bundle["name"], "Kitchen leak")
        self.assertEqual(bundle["claim_number"], "CLM-1")
        self.assertEqual(bundle["conversation_id"], self.conversation_id)
        self.assertIsNone(bundle["selected_policy_document_id"])

        other = self.service.create_conversation("Other")["id"]
        self.add_bundle(conversation_id=other)
        self.assertEqual(self.send("GET", f"/api/bundles/{bundle['id']}"), (200, {"bundle": bundle}))
        self.assertEqual(self.send("GET", path), (200, {"bundles": [bundle]}))

    def test_invalid_create_requests(self):
        path = f"/api/conversations/{self.conversation_id}/bundles"
        self.assertEqual(self.send("POST", path, {})[0], 400)
        self.assertEqual(self.send("POST", path, {"name": "A", "claim_number": 5})[0], 400)
        self.assertEqual(self.send("POST", "/api/conversations/nope/bundles", {"name": "A"})[0], 404)
        self.assertEqual(self.send("GET", "/api/conversations/nope/bundles")[0], 404)

    def test_documents_are_grouped_by_role(self):
        bundle_id = self.add_bundle()
        ids = {role: self.add_document(role) for role in ("claim_form", "estimate", None)}
        for document_id in ids.values():
            self.assertEqual(self.attach(bundle_id, document_id)[0], 200)
        self.add_document("photo")

        documents = self.send("GET", f"/api/bundles/{bundle_id}")[1]["bundle"]["documents"]
        found = {role: [item["id"] for item in items] for role, items in documents.items()}
        self.assertEqual(found, {
            "claim_form": [ids["claim_form"]],
            "policy": [],
            "amendment": [],
            "estimate": [ids["estimate"]],
            "photo": [],
            "unassigned": [ids[None]]
        })

    def test_delete_keeps_documents(self):
        bundle_id, document_id = self.add_bundle(), self.add_document("estimate")
        self.attach(bundle_id, document_id)
        self.assertEqual(self.send("DELETE", f"/api/bundles/{bundle_id}"), (200, {"deleted": True}))
        self.assertEqual(self.send("GET", f"/api/bundles/{bundle_id}")[0], 404)
        status, result = self.send("GET", f"/api/documents/{document_id}")
        self.assertEqual(status, 200)
        self.assertIsNone(result["document"]["bundle_id"])

    def test_unknown_bundle_returns_404(self):
        for method, path, body in (
            ("GET", "/api/bundles/nope", None),
            ("DELETE", "/api/bundles/nope", None),
            ("PATCH", "/api/bundles/nope", {"selected_policy_document_id": None}),
            ("GET", "/api/bundles/nope/policies", None),
            ("POST", "/api/bundles/nope/documents", {"document_id": "x"})
        ):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.send(method, path, body)[0], 404)

    def test_deleting_conversation_removes_bundles(self):
        bundle_id, document_id = self.add_bundle(), self.add_document("policy")
        self.attach(bundle_id, document_id)
        self.service.select_policy(bundle_id, {"selected_policy_document_id": document_id})
        self.assertEqual(self.send("DELETE", f"/api/conversations/{self.conversation_id}")[0], 200)
        self.assertEqual(self.send("GET", f"/api/bundles/{bundle_id}")[0], 404)


if __name__ == "__main__":
    unittest.main()
