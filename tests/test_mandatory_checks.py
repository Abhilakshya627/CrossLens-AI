import unittest

from tests.bundle_test_case import BundleApiTestCase


CLAIM = "Date of incident: 2026-03-10. Reported on 2026-08-01."


class MandatoryCheckTests(BundleApiTestCase):
    def review(self, claim=None, estimate=None, start="2026-01-01", end="2026-06-30"):
        bundle_id = self.add_bundle()
        if start:
            policy = self.add_document("policy")
            self.service.update_document_details(
                policy, {"effective_from": start, "effective_to": end}
            )
            self.attach(bundle_id, policy)
            self.service.select_policy(bundle_id, {"selected_policy_document_id": policy})
        for role, text in (("claim_form", claim), ("estimate", estimate)):
            if text:
                self.attach(bundle_id, self.add_document(role, text=text))
        status, result = self.send("GET", f"/api/bundles/{bundle_id}/review")
        self.assertEqual(status, 200, result)
        self.assertEqual([c["id"] for c in result["checks"]], ["MC-01", "MC-02", "MC-03", "MC-04"])
        self.assertTrue(all(c["reason"] and c["description"] for c in result["checks"]))
        self.assertEqual(result["checks"][3]["status"], "manual")
        return {check["id"]: check for check in result["checks"]}

    def test_passed(self):
        checks = self.review(CLAIM, "Parts $12500.00. Labor $400.00. Total $12900.00.")
        for check_id in ("MC-01", "MC-02", "MC-03"):
            self.assertEqual(checks[check_id]["status"], "passed", checks[check_id])

    def test_failed(self):
        checks = self.review(
            CLAIM, "Parts $600.00. Labor $400.00. Total $1,100.00.", "2026-07-01", "2026-12-31"
        )
        self.assertEqual(checks["MC-01"]["status"], "passed")
        self.assertEqual(checks["MC-02"]["status"], "failed")
        self.assertIn("BEFORE", checks["MC-02"]["reason"])
        self.assertEqual(checks["MC-03"]["status"], "failed")
        self.assertIn("$100.00", checks["MC-03"]["reason"])

    def test_empty_bundle(self):
        checks = self.review(start=None)
        self.assertEqual(checks["MC-01"]["status"], "failed")
        self.assertEqual(checks["MC-02"]["status"], "skipped")
        self.assertEqual(checks["MC-03"]["status"], "skipped")

    def test_incident_date_skips(self):
        for claim, end, reason in (
            (None, "2026-06-30", "no claim form"),
            ("Kitchen leak. Signed 2026-03-10.", "2026-06-30", "No incident date"),
            ("The incident was reported on 2026-03-10.", "2026-06-30", "No incident date"),
            ("Incident date 2026-03-10. Date of loss 2026-03-12.", "2026-06-30", "conflicting"),
            (CLAIM, None, "effective_to")
        ):
            with self.subTest(claim=claim, end=end):
                check = self.review(claim, end=end)["MC-02"]
                self.assertEqual(check["status"], "skipped")
                self.assertIn(reason, check["reason"])

    def test_estimate_skips(self):
        for estimate, reason in (
            ("Work to be priced later.", "No amounts"),
            ("Parts $600.00. Labor $400.00.", "No estimate total"),
            ("Total $400.00.", "No line item"),
            ("Parts $100.00. Labor $100.00. Total $200.00.", "more than once"),
            ("Parts $600.00. Subtotal $650.00. Total $700.00.", "subtotal"),
            ("Parts 600.00. Labor $400.00. Total $1,000.00.", "missing from the extracted facts")
        ):
            with self.subTest(estimate=estimate):
                check = self.review(estimate=estimate)["MC-03"]
                self.assertEqual(check["status"], "skipped", check)
                self.assertIn(reason, check["reason"])

    def test_unknown_bundle(self):
        self.assertEqual(self.send("GET", "/api/bundles/nope/review")[0], 404)


if __name__ == "__main__":
    unittest.main()
