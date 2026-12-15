import unittest

from crosslens.labels import LABELS
from tests.bundle_test_case import BundleApiTestCase, observation


class Phase2Tests(BundleApiTestCase):
    def test_phase2_end_to_end(self):
        bundle_id = self.add_bundle()
        claim = self.add_claim_form(
            bundle_id,
            "Claim number: CLM-77\nPolicy number: BASIC-01\n"
            "Incident date: 2026-03-15\nClaimed amount: $1,250.00"
        )
        policy = self.add_policy(bundle_id, "Policy number: BASIC-01\nExclusions:\n- Damage to the hood")
        estimate = self.add_file(
            bundle_id, "estimate", "estimate.csv",
            b"Claim number,Description,Cost\nCLM-77,Front Bumper,600\nCLM-77,Hood,400\n,Total,1000\n"
        )
        photos = [self.add_photo(bundle_id, name) for name in ("front.png", "top.png")]
        status, _ = self.observe(
            bundle_id,
            [observation("bumper front", description="Cracked")],
            [observation("hood", damage="unclear", limit="Glare")]
        )
        self.assertEqual(status, 200)

        analyzed = self.analyze(bundle_id)
        status, result = self.send("GET", f"/api/bundles/{bundle_id}/findings")
        self.assertEqual(status, 200)
        self.assertEqual(result["findings"], analyzed["findings"])
        self.assertIsNotNone(result["analyzed_at"])

        link_ids = {link["id"] for link in analyzed["links"]}
        documents = {claim, policy, estimate, *photos}
        for finding in result["findings"]:
            self.assertIn(finding["label"], LABELS)
            self.assertTrue(finding["summary"])
            self.assertLessEqual(set(finding["link_ids"]), link_ids)
            for source in finding["sources"]:
                self.assertIn(source["document_id"], documents)
                self.assertIn("page", source)
                self.assertTrue(source["quote"])
            if finding["link_ids"]:
                self.assertGreaterEqual(len(finding["sources"]), 2)
        self.assertEqual({key for item in result["findings"] for key in item["link_ids"]}, link_ids)

        self.assertEqual(
            [(item["kind"], item["label"]) for item in result["findings"]],
            [
                ("identifier", "VERIFIED"),
                ("identifier", "VERIFIED"),
                ("mandatory_check", "VERIFIED"),
                ("mandatory_check", "VERIFIED"),
                ("mandatory_check", "VERIFIED"),
                ("mandatory_check", "REQUIRES HUMAN REVIEW"),
                ("amount", "CONTRADICTED"),
                ("estimate_line", "VERIFIED"),
                ("estimate_line", "REQUIRES HUMAN REVIEW"),
                ("exclusion", "REQUIRES HUMAN REVIEW")
            ]
        )
        amount = next(item for item in result["findings"] if item["kind"] == "amount")
        self.assertEqual(amount["formula"], "$1,250.00 - $1,000.00 = $250.00")
        self.assertEqual([source["document_id"] for source in amount["sources"]], [claim, estimate])


if __name__ == "__main__":
    unittest.main()
