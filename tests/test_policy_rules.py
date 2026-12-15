import json
import tempfile
import unittest
from pathlib import Path

from crosslens.config import PROJECT_ROOT
from crosslens.policy_rules import load_mock_policies, validate_policy


MOCK_DIR = PROJECT_ROOT / "policies" / "mock"


class PolicyRulesTests(unittest.TestCase):
    def test_mock_policies_load(self):
        policies = load_mock_policies(MOCK_DIR)
        self.assertEqual(
            [(p["policy_id"], p["version"], p["effective_from"], p["effective_to"]) for p in policies],
            [
                ("BASIC-01", "1.0", "2026-01-01", "2026-06-30"),
                ("BASIC-01", "2.0", "2026-07-01", "2026-12-31"),
                ("STD-01", "1.0", "2026-01-01", "2026-12-31")
            ]
        )
        self.assertTrue(all("MOCK" in p["policy_name"] for p in policies))
        self.assertNotEqual(policies[0]["deductible"], policies[1]["deductible"])

    def test_every_field_is_required(self):
        policy = load_mock_policies(MOCK_DIR)[0]
        for field in policy:
            with self.subTest(field=field):
                broken = {key: value for key, value in policy.items() if key != field}
                with self.assertRaisesRegex(ValueError, f"broken.json: missing field '{field}'"):
                    validate_policy(broken, "broken.json")

    def test_invalid_values_are_rejected(self):
        policy = load_mock_policies(MOCK_DIR)[0]
        for field, value in (
            ("effective_from", "2026-02-30"),
            ("effective_from", "2026-06-30"),
            ("effective_from", "2026-12-01"),
            ("effective_to", None),
            ("coinsurance_pct", "100.01"),
            ("coinsurance_pct", "-1"),
            ("coverage_limit", "0"),
            ("deductible", "abc"),
            ("deductible", "NaN"),
            ("deductible", 500),
            ("currency", "EUR"),
            ("exclusions", "Flood"),
            ("exclusions", ["Flood", " "])
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaisesRegex(ValueError, f"broken.json: .*{field}"):
                    validate_policy({**policy, field: value}, "broken.json")

    def test_loader_names_the_bad_file(self):
        policy = load_mock_policies(MOCK_DIR)[0]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "over.json"
            path.write_text(json.dumps({**policy, "coinsurance_pct": "120"}))
            with self.assertRaisesRegex(ValueError, "over.json: coinsurance_pct"):
                load_mock_policies(directory)
            path.write_text("{")
            with self.assertRaisesRegex(ValueError, "over.json: not valid JSON"):
                load_mock_policies(directory)


if __name__ == "__main__":
    unittest.main()
