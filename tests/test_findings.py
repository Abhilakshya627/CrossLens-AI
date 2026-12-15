import re
import unittest
from unittest.mock import patch

from crosslens import analysis
from tests.bundle_test_case import BundleApiTestCase, observation


CLAIM = (
    "Claim number: CLM-77\nPolicy number: BASIC-01\n"
    "Incident date: 2026-03-15\nClaimed amount: $1,000.00"
)
ESTIMATE = b"Description,Cost\nFront Bumper,600\nHood,400\nTotal,1000\n"


class FindingTests(BundleApiTestCase):
    def setUp(self):
        super().setUp()
        self.bundle_id = self.add_bundle()

    def findings(self, kind):
        return [item for item in self.analyze(self.bundle_id)["findings"] if item["kind"] == kind]

    def check(self, check_id):
        return next(item for item in self.findings("mandatory_check") if item["summary"].startswith(check_id))

    def missing(self):
        return {item["summary"].split(" missing:")[0]: item for item in self.findings("missing")}

    def test_policy_number(self):
        self.add_claim_form(self.bundle_id, CLAIM)
        for text, label in (
            ("Policy number: basic-01", "VERIFIED"),
            ("Policy number: PLUS-02", "CONTRADICTED"),
            ("General conditions", "INSUFFICIENT EVIDENCE")
        ):
            with self.subTest(text):
                self.add_policy(self.bundle_id, text)
                [finding] = self.findings("identifier")
                self.assertEqual(finding["label"], label)
                self.assertEqual(len(finding["link_ids"]), 0 if label == "INSUFFICIENT EVIDENCE" else 1)
                self.assertIn("BASIC-01", finding["summary"])

    def test_values_are_read_in_full(self):
        for text, expected in (
            ("Policy number: 123 456", ["123 456"]),
            ("Policy No. AB12.34.", ["AB12.34"]),
            ("Policy number:\nIncident date: 2026-03-15", []),
            ("Policy number | P-1 | 2026-03-15", ["P-1"]),
            ("Policy ID: P-1 2026-03-15", ["P-1"])
        ):
            with self.subTest(text):
                pattern = analysis.IDENTIFIERS["policy number"] + analysis.ID_VALUE
                found = re.findall(pattern, text, re.IGNORECASE)
                self.assertEqual([value.strip("-/._") for value in found], expected)
        for text, expected in (
            ("Claimed amount:\nIncident date: 2026-03-15", []),
            ("Claimed amount: 2026-03-15", []),
            ("Claimed amount (USD): 1,250.50", ["1,250.50"]),
            ("Amount claimed is $900.", ["900"])
        ):
            with self.subTest(text):
                self.assertEqual(analysis.CLAIMED_AMOUNT.findall(text), expected)

    def test_incident_date(self):
        self.add_claim_form(self.bundle_id, CLAIM)
        for end, label in (("2026-12-31", "VERIFIED"), ("2026-02-28", "CONTRADICTED")):
            with self.subTest(end):
                self.add_policy(self.bundle_id, "Policy number: BASIC-01", end=end)
                finding = self.check("MC-02")
                self.assertEqual(finding["label"], label)
                self.assertEqual(finding["formula"], f"2026-01-01 <= 2026-03-15 <= {end}")
                self.assertEqual(finding["inputs"]["incident_date"], "2026-03-15")
                self.assertEqual(len(finding["sources"]), 2)

    def test_mandatory_check_labels(self):
        for status, label in (
            ("passed", "VERIFIED"), ("failed", "CONTRADICTED"),
            ("skipped", "INSUFFICIENT EVIDENCE"), ("manual", "REQUIRES HUMAN REVIEW")
        ):
            result = {
                "id": "MC-09", "description": "Check.", "status": status, "reason": "Reason.", "formula": "1 = 1",
                "inputs": {"a": 1}, "sources": []
            }
            with self.subTest(status), patch.object(analysis, "run_checks", return_value=[result]):
                [finding] = self.findings("mandatory_check")
                self.assertEqual(
                    (finding["label"], finding["formula"], finding["inputs"]), (label, "1 = 1", {"a": 1})
                )

    def test_everything_missing(self):
        missing = self.missing()
        self.assertEqual(set(missing), {
            "Claim form", "Selected policy", "Estimate", "Photo", "Claim number", "Policy number",
            "Incident date", "Estimate total"
        })
        self.assertEqual({item["label"] for item in missing.values()}, {"INSUFFICIENT EVIDENCE"})

    def test_only_the_estimate_missing(self):
        self.add_claim_form(self.bundle_id, CLAIM)
        self.add_policy(self.bundle_id, "Policy number: BASIC-01")
        self.add_photo(self.bundle_id)
        missing = self.missing()
        self.assertEqual(set(missing), {"Estimate", "Estimate total"})
        self.assertEqual(missing["Estimate"]["summary"], "Estimate missing: the bundle has no estimate.")

    def test_claimed_amount_differs_from_total(self):
        claim = self.add_claim_form(self.bundle_id, CLAIM.replace("1,000.00", "1,250.00"))
        estimate = self.add_file(self.bundle_id, "estimate", "estimate.csv", ESTIMATE)
        self.assertEqual(self.check("MC-03")["label"], "VERIFIED")
        [finding] = self.findings("amount")
        self.assertEqual(finding["label"], "CONTRADICTED")
        self.assertEqual(finding["formula"], "$1,250.00 - $1,000.00 = $250.00")
        self.assertEqual([source["document_id"] for source in finding["sources"]], [claim, estimate])
        self.assertIn("1,250.00", finding["sources"][0]["quote"])

    def test_pdf_estimate_total(self):
        self.add_claim_form(self.bundle_id, CLAIM)
        estimate = self.add_document(
            "estimate", text="Bumper: $600.00\nHood: $400.00\nSubtotal: $900.00\nTotal: $1,000.00"
        )
        self.attach(self.bundle_id, estimate)
        [finding] = self.findings("amount")
        self.assertEqual(finding["label"], "VERIFIED")
        self.assertEqual(finding["sources"][1]["quote"], "Total: $1,000.00")

    def test_estimate_arithmetic(self):
        for content, label in (
            (ESTIMATE, "VERIFIED"),
            (b"Item,Amount\nBumper,600\nHood,300\nTotal,1000\n", "CONTRADICTED"),
            (b"Item,Amount\nBumper,600\nHood,400\n", "INSUFFICIENT EVIDENCE"),
            (b"Item,Amount\nBumper,600\nHood,tbd\nTotal,1000\n", "INSUFFICIENT EVIDENCE"),
            (b"Item,Qty,Price\nBumper,2,500\nTotal,,1000\n", "INSUFFICIENT EVIDENCE"),
            (b"Item,Qty,Price,Line Total\nBumper,2,500,1000\nSubtotal,,,1000\nTotal,,,1000\n", "VERIFIED")
        ):
            with self.subTest(content):
                document_id = self.add_file(self.bundle_id, "estimate", "estimate.csv", content)
                finding = self.check("MC-03")
                self.assertEqual(finding["label"], label, finding["summary"])
                self.assertEqual(bool(finding["formula"]), label != "INSUFFICIENT EVIDENCE")
                self.service.delete_document(document_id)

    def test_estimate_lines_use_photo_results(self):
        self.add_file(self.bundle_id, "estimate", "estimate.csv", b"Part,Cost\nBumper,1\nHood,1\nGrille,1\nSales tax,1\nTotal,4\n")
        self.add_photo(self.bundle_id)
        self.observe(self.bundle_id, [observation("bumper"), observation("hood", damage="no")])
        self.assertEqual(
            [(item["label"], len(item["link_ids"])) for item in self.findings("estimate_line")],
            [("VERIFIED", 1), ("REQUIRES HUMAN REVIEW", 1), ("INSUFFICIENT EVIDENCE", 0)]
        )

    def test_exclusions_match_whole_names(self):
        self.add_policy(
            self.bundle_id,
            "1. Cover\nThe policy covers the grille.\n2. Exclusions\n- Bumper stickers\n"
            "3. Other\nWear to the hood is excluded. The grille is covered."
        )
        self.add_file(self.bundle_id, "estimate", "estimate.csv", b"Part,Cost\nBump,1\nHood,1\nGrille,1\n")
        [finding] = self.findings("exclusion")
        self.assertEqual(finding["label"], "REQUIRES HUMAN REVIEW")
        self.assertIn("Wear to the hood is excluded", finding["summary"])

    def test_unknown_bundle_and_not_analyzed(self):
        self.assertEqual(self.send("GET", "/api/bundles/missing/findings")[0], 404)
        self.assertEqual(self.send("POST", "/api/bundles/missing/analyze")[0], 404)
        self.assertEqual(
            self.send("GET", f"/api/bundles/{self.bundle_id}/findings"),
            (200, {"bundle_id": self.bundle_id, "analyzed_at": None, "findings": []})
        )


if __name__ == "__main__":
    unittest.main()
