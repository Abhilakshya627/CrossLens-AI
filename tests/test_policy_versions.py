import unittest

from tests.bundle_test_case import BundleApiTestCase


class PolicyVersionTests(BundleApiTestCase):
    def patch(self, document_id, **body):
        return self.send("PATCH", f"/api/documents/{document_id}", body)

    def select(self, bundle_id, document_id):
        return self.send(
            "PATCH", f"/api/bundles/{bundle_id}", {"selected_policy_document_id": document_id}
        )

    def test_version_and_dates_are_stored(self):
        document_id = self.add_document()
        status, _ = self.patch(
            document_id, role="policy", policy_version="v2",
            effective_from="2026-01-01", effective_to="2026-12-31"
        )
        self.assertEqual(status, 200)
        document = self.send("GET", f"/api/documents/{document_id}")[1]["document"]
        self.assertEqual(document["policy_version"], "v2")
        self.assertEqual(document["effective_from"], "2026-01-01")
        self.assertEqual(document["effective_to"], "2026-12-31")

    def test_invalid_dates_return_400(self):
        document_id = self.add_document("policy")
        for body in (
            {"effective_from": "2026-02-30"},
            {"effective_from": "20260101"},
            {"effective_from": 2026},
            {"effective_to": "2026-12-31"},
            {"effective_from": "2026-06-01", "effective_to": "2026-06-01"},
            {"effective_from": "2026-06-01", "effective_to": "2026-01-01"},
            {"policy_version": " "}
        ):
            with self.subTest(body=body):
                self.assertEqual(self.patch(document_id, **body)[0], 400)
        # A new end date is checked against the start date already stored.
        self.assertEqual(self.patch(document_id, effective_from="2026-06-01")[0], 200)
        self.assertEqual(self.patch(document_id, effective_to="2026-05-01")[0], 400)

    def test_other_roles_ignore_version_fields(self):
        document_id = self.add_document("photo")
        status, result = self.patch(document_id, policy_version=None, effective_from=None)
        self.assertEqual(status, 200)
        status, result = self.patch(document_id, policy_version="v1")
        self.assertEqual(status, 200)
        self.assertIsNone(result["document"]["policy_version"])

    def test_amendment_parent_must_be_policy_in_same_conversation(self):
        policy, amendment = self.add_document("policy"), self.add_document("amendment")
        other = self.service.create_conversation("Other")["id"]
        status, result = self.patch(amendment, parent_policy_document_id=policy)
        self.assertEqual(status, 200)
        self.assertEqual(result["document"]["parent_policy_document_id"], policy)
        for parent in (self.add_document("policy", other), self.add_document("photo"), "nope"):
            self.assertEqual(self.patch(amendment, parent_policy_document_id=parent)[0], 400)
        self.assertEqual(self.patch(policy, parent_policy_document_id=policy)[0], 400)

    def test_select_and_list_policies(self):
        bundle_id = self.add_bundle()
        old, new = self.add_document("policy"), self.add_document("policy")
        self.patch(old, policy_version="v1", effective_from="2025-01-01", effective_to="2025-12-31")
        self.patch(new, policy_version="v2", effective_from="2026-01-01")
        for document_id in (old, new, self.add_document("amendment")):
            self.attach(bundle_id, document_id)

        status, result = self.select(bundle_id, new)
        self.assertEqual(status, 200)
        self.assertEqual(result["bundle"]["selected_policy_document_id"], new)
        status, result = self.send("GET", f"/api/bundles/{bundle_id}/policies")
        self.assertEqual(status, 200)
        self.assertEqual(result["selected_policy_document_id"], new)
        policies = {item["document_id"]: item for item in result["policies"]}
        self.assertEqual(set(policies), {old, new})
        self.assertEqual(policies[old], {
            "document_id": old, "filename": "file.pdf", "policy_version": "v1",
            "effective_from": "2025-01-01", "effective_to": "2025-12-31", "selected": False
        })
        self.assertTrue(policies[new]["selected"])

    def test_invalid_selections_return_400(self):
        bundle_id = self.add_bundle()
        estimate = self.add_document("estimate")
        self.attach(bundle_id, estimate)
        for document_id in (self.add_document("policy"), estimate, "nope", 5):
            with self.subTest(document_id=document_id):
                self.assertEqual(self.select(bundle_id, document_id)[0], 400)
        self.assertEqual(self.send("PATCH", f"/api/bundles/{bundle_id}", {"name": "x"})[0], 400)

    def test_selection_and_parent_clear_when_policy_changes_role_or_is_deleted(self):
        bundle_id, policy = self.add_bundle(), self.add_document("policy")
        amendment = self.add_document("amendment")
        self.attach(bundle_id, policy)

        def link():
            self.assertEqual(self.patch(policy, role="policy")[0], 200)
            self.assertEqual(self.select(bundle_id, policy)[0], 200)
            self.assertEqual(self.patch(amendment, parent_policy_document_id=policy)[0], 200)

        def assert_cleared():
            self.assertIsNone(self.service.get_bundle(bundle_id)["selected_policy_document_id"])
            self.assertIsNone(self.service.get_document(amendment)["parent_policy_document_id"])

        link()
        self.patch(policy, role="estimate")
        assert_cleared()
        link()
        self.assertEqual(self.send("DELETE", f"/api/documents/{policy}")[0], 200)
        assert_cleared()


if __name__ == "__main__":
    unittest.main()
