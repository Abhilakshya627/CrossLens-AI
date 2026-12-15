import unittest

from tests.bundle_test_case import BundleApiTestCase, observation


CLAIM = (
    "Claim number: CLM-77\nPolicy number: BASIC-01\n"
    "Incident date: 2026-03-15\nClaimed amount: $1,000.00"
)
POLICY = "Policy number: BASIC-01\nExclusions:\n- Damage to the hood\n- Racing"
ESTIMATE = b"Claim number,Description,Cost\nCLM-77,Front Bumper,600\nCLM-77,Hood,400\n,Total,1000\n"


class LinkingTests(BundleApiTestCase):
    def setUp(self):
        super().setUp()
        self.bundle_id = self.add_bundle()

    def fill(self, claim=CLAIM, policy=POLICY):
        self.claim = self.add_claim_form(self.bundle_id, claim)
        self.policy = self.add_policy(self.bundle_id, policy)
        self.estimate = self.add_file(self.bundle_id, "estimate", "estimate.csv", ESTIMATE)
        self.photo = self.add_photo(self.bundle_id)
        self.observe(self.bundle_id, [observation("front bumper", description="Cracked")])

    def links(self, link_type):
        return [link for link in self.analyze(self.bundle_id)["links"] if link["link_type"] == link_type]

    def graph(self):
        status, graph = self.send("GET", f"/api/evidence/graph?bundle_id={self.bundle_id}")
        self.assertEqual(status, 200, graph)
        return graph, [edge for edge in graph["edges"] if edge.get("link_id")]

    def test_every_link_type_is_stored_with_both_sources(self):
        self.fill()
        links = self.analyze(self.bundle_id)["links"]
        self.assertEqual(
            {(link["link_type"], link["source_a"]["document_id"], link["source_b"]["document_id"], link["status"])
             for link in links},
            {
                ("identifier", self.claim, self.estimate, "VERIFIED"),
                ("identifier", self.claim, self.policy, "VERIFIED"),
                ("date", self.claim, self.policy, "VERIFIED"),
                ("amount", self.claim, self.estimate, "VERIFIED"),
                ("estimate_photo", self.estimate, self.photo, "VERIFIED"),
                ("exclusion", self.policy, self.estimate, "REQUIRES HUMAN REVIEW")
            }
        )
        for link in links:
            for source in (link["source_a"], link["source_b"]):
                self.assertTrue(source["quote"])
                self.assertIn("page", source)
        exclusion = next(link for link in links if link["link_type"] == "exclusion")
        self.assertIn("Damage to the hood", exclusion["source_a"]["quote"])
        self.assertEqual(exclusion["source_b"]["row"], 2)

    def test_a_link_without_a_source_is_rejected(self):
        link = {
            "id": "x", "link_type": "identifier", "source_a": {"document_id": "a", "quote": "a"},
            "source_b": {}, "value": "1", "status": "VERIFIED"
        }
        with self.assertRaises(ValueError):
            self.service.store.save_analysis(self.bundle_id, [link], [])
        self.assertEqual(self.service.store.list_evidence_links(self.bundle_id), [])

    def test_unclear_identifiers_are_not_linked(self):
        self.fill(claim=CLAIM + "\nPolicy number: BASIC-02")
        links = self.links("identifier")
        self.assertEqual([link["value"] for link in links], ["CLM-77"])

    def test_supports_and_contradicts_edges(self):
        self.fill(claim=CLAIM.replace("BASIC-01", "BASIC-99"))
        links = {link["id"]: link for link in self.analyze(self.bundle_id)["links"]}
        graph, edges = self.graph()
        expected = {"VERIFIED": "supports", "CONTRADICTED": "contradicts"}
        self.assertEqual(
            {edge["link_id"]: edge["type"] for edge in edges},
            {key: expected[link["status"]] for key, link in links.items() if link["status"] in expected}
        )
        self.assertEqual({edge["type"] for edge in edges}, {"supports", "contradicts"})
        node_ids = {node["id"] for node in graph["nodes"]}
        for edge in edges:
            self.assertLessEqual({edge["source"], edge["target"]}, node_ids)

    def test_graph_scope(self):
        self.fill()
        other = self.add_document("photo")
        graph, _ = self.graph()
        self.assertNotIn(other, {node["id"] for node in graph["nodes"]})
        empty = self.add_bundle("Empty")
        self.assertEqual(
            self.send("GET", f"/api/evidence/graph?bundle_id={empty}"), (200, {"nodes": [], "edges": []})
        )
        self.assertEqual(self.send("GET", "/api/evidence/graph?bundle_id=missing")[0], 404)

    def test_changes_clear_old_results(self):
        self.fill()
        changes = {
            "detach": lambda: self.send("DELETE", f"/api/bundles/{self.bundle_id}/documents/{self.photo}"),
            "attach": lambda: self.attach(self.bundle_id, self.photo),
            "observe": lambda: self.observe(self.bundle_id, [observation("hood")]),
            "details": lambda: self.service.update_document_details(self.policy, {"effective_to": "2026-06-30"}),
            "policy": lambda: self.service.select_policy(self.bundle_id, {"selected_policy_document_id": None}),
            "delete": lambda: self.service.delete_document(self.estimate)
        }
        for name, change in changes.items():
            with self.subTest(name):
                self.assertTrue(self.analyze(self.bundle_id)["links"] or name in ("policy", "delete"))
                change()
                self.assertEqual(self.service.store.list_evidence_links(self.bundle_id), [])
                self.assertIsNone(self.service.list_findings(self.bundle_id)["analyzed_at"])
                self.assertEqual(self.graph()[1], [])


if __name__ == "__main__":
    unittest.main()
