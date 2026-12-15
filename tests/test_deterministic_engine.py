import datetime
from decimal import Decimal
import unittest

from crosslens.deterministic_engine import (
    DeterministicEngine,
    DeterministicResult,
    extract_all_dates,
    extract_all_monetary_amounts,
    parse_date,
    parse_monetary_amount,
    verify_deductible_and_limit,
    verify_line_item_summation,
    verify_policy_date_window,
)


class TestDeterministicEngine(unittest.TestCase):

    def test_parse_monetary_amount(self):
        self.assertEqual(parse_monetary_amount("$12,500.50"), Decimal("12500.50"))
        self.assertEqual(parse_monetary_amount("1,000 USD"), Decimal("1000.00"))
        self.assertEqual(parse_monetary_amount("EUR 450"), Decimal("450.00"))
        self.assertEqual(parse_monetary_amount("£3,250.75"), Decimal("3250.75"))

    def test_extract_all_monetary_amounts(self):
        text = "Invoice lists parts at $1,200.00, labor at $800.50, and total $2,000.50."
        amounts = extract_all_monetary_amounts(text)
        self.assertEqual(len(amounts), 3)
        self.assertEqual(amounts[0][1], Decimal("1200.00"))
        self.assertEqual(amounts[1][1], Decimal("800.50"))
        self.assertEqual(amounts[2][1], Decimal("2000.50"))

    def test_amounts_without_commas_are_read_in_full(self):
        for text, expected in (
            ("$12500.00", "12500.00"),
            ("$12,500.00", "12500.00"),
            ("$1234567", "1234567.00"),
            ("12500 USD", "12500.00"),
            ("12500.50", "12500.50"),
            ("$999", "999.00"),
            ("$1,000,000", "1000000.00")
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_monetary_amount(text), Decimal(expected))
        amounts = extract_all_monetary_amounts("Paid $12500.00, then 3000 dollars and $1,250.")
        self.assertEqual(
            [amount for _, amount in amounts],
            [Decimal("12500.00"), Decimal("3000.00"), Decimal("1250.00")]
        )

        result = DeterministicEngine.evaluate(
            "The claim of $12500 is within the $5000 policy limit.", [], []
        )
        self.assertEqual(result.status, "CONTRADICTED")
        self.assertEqual(result.calculated_values["claim_amount"], 12500.0)
        self.assertEqual(result.calculated_values["limit_amount"], 5000.0)

    def test_parse_dates(self):
        self.assertEqual(parse_date("2024-06-15"), datetime.date(2024, 6, 15))
        self.assertEqual(parse_date("06/15/2024"), datetime.date(2024, 6, 15))
        self.assertEqual(parse_date("June 15, 2024"), datetime.date(2024, 6, 15))

    def test_verify_deductible_and_limit(self):
        # Claim below deductible
        res = verify_deductible_and_limit(Decimal("500"), Decimal("1000"), Decimal("50000"))
        self.assertEqual(res.status, "VERIFIED")
        self.assertEqual(res.calculated_values["approved_payout"], 0.0)
        self.assertEqual(res.calculated_values["out_of_pocket"], 500.0)

        # Claim within limit after deductible
        res = verify_deductible_and_limit(Decimal("12500"), Decimal("1000"), Decimal("50000"))
        self.assertEqual(res.status, "VERIFIED")
        self.assertEqual(res.calculated_values["approved_payout"], 11500.0)
        self.assertEqual(res.calculated_values["out_of_pocket"], 1000.0)
        self.assertFalse(res.calculated_values["exceeds_limit"])

        # Claim exceeding policy limit
        res = verify_deductible_and_limit(Decimal("65000"), Decimal("1000"), Decimal("50000"))
        self.assertEqual(res.status, "VERIFIED")
        self.assertEqual(res.calculated_values["approved_payout"], 50000.0)
        self.assertEqual(res.calculated_values["out_of_pocket"], 15000.0)
        self.assertTrue(res.calculated_values["exceeds_limit"])

    def test_verify_line_item_summation(self):
        items = [
            ("Labor", Decimal("2000.00")),
            ("Parts", Decimal("2200.00")),
            ("Tax", Decimal("300.00"))
        ]
        # Exact match
        res = verify_line_item_summation(items, Decimal("4500.00"))
        self.assertEqual(res.status, "VERIFIED")
        self.assertEqual(res.calculated_values["discrepancy"], 0.0)

        # Discrepancy / mismatch
        res_fail = verify_line_item_summation(items, Decimal("5000.00"))
        self.assertEqual(res_fail.status, "CONTRADICTED")
        self.assertEqual(res_fail.calculated_values["discrepancy"], 500.0)

    def test_verify_policy_date_window(self):
        start = datetime.date(2024, 1, 1)
        end = datetime.date(2024, 12, 31)

        # Within window
        res = verify_policy_date_window(datetime.date(2024, 6, 1), start, end)
        self.assertEqual(res.status, "VERIFIED")

        # Before start
        res_early = verify_policy_date_window(datetime.date(2023, 12, 15), start, end)
        self.assertEqual(res_early.status, "CONTRADICTED")

        # After end
        res_late = verify_policy_date_window(datetime.date(2025, 1, 15), start, end)
        self.assertEqual(res_late.status, "CONTRADICTED")

    def test_evaluate_claim_comparisons(self):
        # 1. Claim asserts $15,000 exceeds $10,000 limit -> True -> VERIFIED
        res = DeterministicEngine.evaluate(
            "The claim amount of $15,000 exceeds the policy limit of $10,000",
            [],
            []
        )
        self.assertIsNotNone(res)
        self.assertEqual(res.status, "VERIFIED")
        self.assertIn("exceeds the limit", res.findings[0])

        # 2. Claim asserts $15,000 is within $10,000 limit -> False -> CONTRADICTED
        res = DeterministicEngine.evaluate(
            "The repair cost of $15,000 is within the policy limit of $10,000",
            [],
            []
        )
        self.assertIsNotNone(res)
        self.assertEqual(res.status, "CONTRADICTED")
        self.assertIn("Contradicted by calculation", res.findings[0])

        # 3. Claim asserts $4,500 is within $10,000 limit -> True -> VERIFIED
        res = DeterministicEngine.evaluate(
            "The repair cost of $4,500 is within the policy limit of $10,000",
            [],
            []
        )
        self.assertIsNotNone(res)
        self.assertEqual(res.status, "VERIFIED")

    def test_evaluate_claim_with_retrieved_facts(self):
        # Claim specifies only claim amount, gets limit from facts
        facts = [
            {
                "statement": "Maximum policy coverage limit is $25,000 per incident.",
                "evidence_quote": "Maximum coverage limit is $25,000.",
                "category": "obligation"
            }
        ]
        res = DeterministicEngine.evaluate(
            "The claim amount of $30,000 exceeds the policy limit",
            facts,
            []
        )
        self.assertIsNotNone(res)
        self.assertEqual(res.status, "VERIFIED")
        self.assertEqual(res.calculated_values["limit_amount"], 25000.0)


if __name__ == "__main__":
    unittest.main()
