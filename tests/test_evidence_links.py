import unittest

from tests.bundle_test_case import BundleApiTestCase, observation


class EvidenceLinkTests(BundleApiTestCase):
    def setUp(self):
        super().setUp()
        self.bundle_id = self.add_bundle()

    def links(self):
        status, result = self.send("GET", f"/api/bundles/{self.bundle_id}/evidence-links")
        self.assertEqual(status, 200, result)
        return result

    def test_lines_are_linked_to_visible_photos(self):
        self.add_file(
            self.bundle_id, "estimate", "estimate.csv",
            b"Item No,Description,Cost\n1,Front Bumper,500\n2,Hood,300\n3,Left headlight,150\n"
        )
        for name in ("a.png", "b.png"):
            self.add_photo(self.bundle_id, name)
        _, observed = self.observe(
            self.bundle_id,
            [observation("bumper front", description="Cracked"), observation("left headlight", False, "no")],
            [observation("hood", damage="unclear", limit="Glare")]
        )
        first, second = [photo["document_id"] for photo in observed["photos"]]

        result = self.links()
        self.assertEqual(result["reasons"], [])
        self.assertEqual(
            [(line["description"], line["status"]) for line in result["lines"]],
            [
                ("Front Bumper", "VERIFIED"),
                ("Hood", "REQUIRES HUMAN REVIEW"),
                ("Left headlight", "INSUFFICIENT EVIDENCE")
            ]
        )
        bumper, hood, headlight = [line["photos"] for line in result["lines"]]
        self.assertEqual([(p["document_id"], p["image_id"], p["damage"]) for p in bumper], [(first, "IMG_1_1", "yes")])
        self.assertEqual([(p["document_id"], p["damage"]) for p in hood], [(second, "unclear")])
        self.assertEqual(headlight, [])

    def test_column_names(self):
        for header, filename in ((b"ITEM\tCost", "a.tsv"), (b" Part \tCost", "b.tsv")):
            self.add_file(self.bundle_id, "estimate", filename, header + b"\nHood\t300\n\t20\n")
        lines = self.links()["lines"]
        self.assertEqual([line["description"] for line in lines], ["Hood", "Hood"])

    def test_unreadable_estimates_return_a_reason(self):
        self.assertEqual(self.links()["reasons"], ["The bundle has no estimate."])
        self.add_file(self.bundle_id, "estimate", "codes.csv", b"code,cost\nA1,300\n")
        self.add_file(self.bundle_id, "estimate", "empty.csv", b"item,cost\n")
        self.attach(self.bundle_id, self.add_document("estimate"))
        result = self.links()
        self.assertEqual(result["lines"], [])
        reasons = " ".join(result["reasons"])
        for text in ("codes.csv: No description, item or part column",
                     "empty.csv: The estimate has no line items", "file.pdf: Line items can only"):
            self.assertIn(text, reasons)

    def test_unknown_bundle(self):
        self.assertEqual(self.send("GET", "/api/bundles/nope/evidence-links")[0], 404)


if __name__ == "__main__":
    unittest.main()
