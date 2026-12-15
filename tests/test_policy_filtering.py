import unittest
from unittest.mock import patch

from tests.bundle_test_case import BundleApiTestCase


QUERY = "mold damage deductible"


class PolicyFilteringTests(BundleApiTestCase):
    def setUp(self):
        super().setUp()
        self.bundle_id = self.add_bundle()
        self.docs = {
            "old": self.add_document("policy", text="Mold damage deductible is $500. Mold damage is covered."),
            "new": self.add_document("policy", text="The deductible is $1,000 for any loss."),
            "old_amendment": self.add_document("amendment", text="Mold damage deductible amended to $400."),
            "new_amendment": self.add_document("amendment", text="Deductible amended to $900."),
            "loose_amendment": self.add_document("amendment", text="Mold damage deductible waived."),
            "claim_form": self.add_document("claim_form", text="Claim for mold damage in the kitchen."),
            "unassigned": self.add_document(text="Mold damage deductible notes.")
        }
        for name in ("old", "new"):
            self.service.update_document_details(
                self.docs[f"{name}_amendment"], {"parent_policy_document_id": self.docs[name]}
            )
        for document_id in self.docs.values():
            self.attach(self.bundle_id, document_id)

    def select(self, name):
        self.service.select_policy(
            self.bundle_id, {"selected_policy_document_id": self.docs[name]}
        )

    def found(self, **options):
        chunks, _ = self.service.retrieve(QUERY, limit=50, **options)
        names = {document_id: name for name, document_id in self.docs.items()}
        return [names[chunk["document_id"]] for chunk in chunks]

    def test_only_the_selected_version_is_searched(self):
        # Unfiltered, the old version matches the query better than the new one.
        unfiltered = self.found()
        self.assertLess(unfiltered.index("old"), unfiltered.index("new"))

        self.select("new")
        self.assertEqual(
            set(self.found(bundle_id=self.bundle_id)), {"new", "new_amendment", "claim_form"}
        )
        self.select("old")
        self.assertEqual(
            set(self.found(bundle_id=self.bundle_id)), {"old", "old_amendment", "claim_form"}
        )

    def test_without_bundle_id_nothing_changes(self):
        before = self.service.retrieve(QUERY, conversation_id=self.conversation_id)
        self.select("new")
        self.assertEqual(self.service.retrieve(QUERY, conversation_id=self.conversation_id), before)
        self.assertEqual(set(self.found(conversation_id=self.conversation_id)), set(self.docs))
        self.assertNotIn("message", before[1])

    def test_chat_and_verify_use_the_bundle(self):
        self.select("new")
        verification = {
            "status": "VERIFIED", "reasoning": "Stated.", "supporting_evidence_ids": [],
            "contradicting_evidence_ids": [], "qualifying_evidence_ids": [], "missing_information": []
        }
        for path, body, reply in (
            ("/api/chat", {"query": QUERY}, {"answer": "A", "status": "ANSWERED", "citation_ids": []}),
            ("/api/verify", {"claim": QUERY}, verification)
        ):
            with self.subTest(path=path), patch.object(
                self.service.llm, "generate_json", return_value=reply
            ) as generate:
                status, result = self.send("POST", path, {**body, "bundle_id": self.bundle_id})
                self.assertEqual(status, 200, result)
                prompt = generate.call_args.args[1]
                self.assertIn("$1,000", prompt)
                self.assertNotIn("$500", prompt)
                self.assertNotIn("$400", prompt)

    def test_no_selected_policy_returns_message_without_searching(self):
        with patch.object(self.service.store, "search") as search:
            status, chat = self.send("POST", "/api/chat", {"query": QUERY, "bundle_id": self.bundle_id})
            self.assertEqual(status, 200)
            self.assertIn("No policy version is selected", chat["answer"])
            self.assertEqual(chat["conversation_id"], self.conversation_id)
            status, result = self.send("POST", "/api/verify", {"claim": QUERY, "bundle_id": self.bundle_id})
            self.assertEqual(status, 200)
            self.assertIn("No policy version is selected", result["reasoning"])
            self.assertEqual(result["status"], "INSUFFICIENT EVIDENCE")
            search.assert_not_called()

    def test_mismatched_requests_are_rejected(self):
        self.select("new")
        other = self.service.create_conversation("Other")["id"]
        for extra, expected in (
            ({"bundle_id": "nope"}, 404),
            ({"bundle_id": ["x"]}, 400),
            ({"bundle_id": self.bundle_id, "conversation_id": other}, 400),
            ({"bundle_id": self.bundle_id, "document_ids": [self.docs["old"]]}, 400)
        ):
            with self.subTest(extra=extra):
                self.assertEqual(self.send("POST", "/api/chat", {"query": QUERY, **extra})[0], expected)
        self.assertEqual(self.service.store.get_messages(self.conversation_id), [])
        self.assertEqual(
            self.found(bundle_id=self.bundle_id, document_ids=[self.docs["claim_form"]]), ["claim_form"]
        )


if __name__ == "__main__":
    unittest.main()
