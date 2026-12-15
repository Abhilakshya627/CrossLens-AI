"""
Deterministic Financial and Insurance Verification Engine for CrossLens AI.

Enforces zero-hallucination arithmetic and rule-based verification:
- Calculations, summations, deductibles, limits, co-pays, and date windows
  are calculated deterministically with exact mathematical precision.
- Natural language claims asserting numerical or temporal facts are evaluated
  against source facts using deterministic algorithms.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from . import labels


@dataclass
class DeterministicResult:
    is_applicable: bool = False
    status: str = labels.INSUFFICIENT_EVIDENCE
    rule_type: str = "none"
    formula: str = ""
    calculated_values: Dict[str, Any] = field(default_factory=dict)
    findings: List[str] = field(default_factory=list)
    evidence_quotes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ----------------------------------------------------------------------
# Parsing Utilities
# ----------------------------------------------------------------------

CURRENCY_PATTERN = re.compile(
    r"(?:\$|USD|EUR|€|GBP|£)\s*([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)|"
    r"([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)\s*(?:USD|EUR|GBP|dollars|cents)",
    re.IGNORECASE
)

DATE_PATTERNS = [
    # YYYY-MM-DD
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "%Y-%m-%d"),
    # MM/DD/YYYY
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "%m/%d/%Y"),
    # Month DD, YYYY
    (
        re.compile(
            r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})\b",
            re.IGNORECASE
        ),
        "%B %d %Y"
    )
]


def parse_monetary_amount(text: str) -> Optional[Decimal]:
    """Parse a monetary amount string into a Decimal with two decimal places."""
    if not text:
        return None
    match = CURRENCY_PATTERN.search(text)
    if not match:
        # Fallback to plain number
        plain = re.search(r"\b([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)\b", text)
        if not plain:
            return None
        raw_val = plain.group(1).replace(",", "")
    else:
        raw_val = (match.group(1) or match.group(2)).replace(",", "")

    try:
        dec = Decimal(raw_val).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return dec
    except Exception:
        return None


def extract_all_monetary_amounts(text: str) -> List[Tuple[str, Decimal]]:
    """Extract all labeled or raw currency amounts from text."""
    results = []
    for match in CURRENCY_PATTERN.finditer(text):
        matched_str = match.group(0).strip()
        val_str = (match.group(1) or match.group(2)).replace(",", "")
        try:
            dec = Decimal(val_str).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            results.append((matched_str, dec))
        except Exception:
            continue
    return results


def parse_date(text: str) -> Optional[datetime.date]:
    """Parse a date string into a datetime.date object."""
    if not text:
        return None
    for pattern, date_fmt in DATE_PATTERNS:
        match = pattern.search(text)
        if match:
            date_str = match.group(0).replace(",", "")
            # Normalize whitespace
            date_str = " ".join(date_str.split())
            try:
                dt = datetime.datetime.strptime(date_str, date_fmt).date()
                return dt
            except ValueError:
                continue
    return None


def extract_all_dates(text: str) -> List[Tuple[str, datetime.date]]:
    """Extract all date strings and parsed datetime.date objects from text."""
    results = []
    for pattern, date_fmt in DATE_PATTERNS:
        for match in pattern.finditer(text):
            date_str = match.group(0).replace(",", "")
            date_str = " ".join(date_str.split())
            try:
                dt = datetime.datetime.strptime(date_str, date_fmt).date()
                results.append((match.group(0).strip(), dt))
            except ValueError:
                continue
    return results


# ----------------------------------------------------------------------
# Deterministic Financial Evaluators
# ----------------------------------------------------------------------

def verify_line_item_summation(
    line_items: List[Tuple[str, Decimal]],
    stated_total: Decimal,
    tolerance: Decimal = Decimal("0.01")
) -> DeterministicResult:
    """
    Verify whether the sum of line items matches a stated total.
    """
    if not line_items:
        return DeterministicResult(
            is_applicable=True,
            status=labels.INSUFFICIENT_EVIDENCE,
            rule_type="summation_audit",
            findings=["No line items provided to sum."]
        )

    calculated_sum = sum(item[1] for item in line_items)
    discrepancy = (stated_total - calculated_sum).quantize(Decimal("0.01"))
    formula = " + ".join(f"${item[1]}" for item in line_items) + f" = ${calculated_sum}"

    calculated_values = {
        "line_items": [{"description": item[0], "amount": float(item[1])} for item in line_items],
        "calculated_sum": float(calculated_sum),
        "stated_total": float(stated_total),
        "discrepancy": float(discrepancy)
    }

    if abs(discrepancy) <= tolerance:
        return DeterministicResult(
            is_applicable=True,
            status=labels.VERIFIED,
            rule_type="summation_audit",
            formula=formula,
            calculated_values=calculated_values,
            findings=[
                f"Line item sum (${calculated_sum:,.2f}) exactly matches the stated total (${stated_total:,.2f})."
            ]
        )
    else:
        return DeterministicResult(
            is_applicable=True,
            status=labels.CONTRADICTED,
            rule_type="summation_audit",
            formula=formula,
            calculated_values=calculated_values,
            findings=[
                f"Sum of line items (${calculated_sum:,.2f}) does not match stated total (${stated_total:,.2f}). "
                f"Discrepancy: ${discrepancy:,.2f}."
            ]
        )


def verify_deductible_and_limit(
    claim_amount: Decimal,
    deductible: Decimal,
    coverage_limit: Decimal,
    coinsurance_pct: Decimal = Decimal("0.0")
) -> DeterministicResult:
    """
    Deterministically calculate insurance claim payouts according to standard policy logic:
    1. Net After Deductible = max(0, Claim Amount - Deductible)
    2. Coinsurance Share = Net * (Coinsurance % / 100)
    3. Payable Before Limit = Net - Coinsurance Share
    4. Approved Payout = min(Payable Before Limit, Coverage Limit)
    5. Claimant Out-of-Pocket = Claim Amount - Approved Payout
    """
    claim_amount = claim_amount.quantize(Decimal("0.01"))
    deductible = deductible.quantize(Decimal("0.01"))
    coverage_limit = coverage_limit.quantize(Decimal("0.01"))
    coinsurance_pct = coinsurance_pct.quantize(Decimal("0.01"))

    net_after_deductible = max(Decimal("0.00"), claim_amount - deductible)
    coinsurance_amt = (net_after_deductible * (coinsurance_pct / Decimal("100.0"))).quantize(Decimal("0.01"))
    payable_before_limit = net_after_deductible - coinsurance_amt
    approved_payout = min(payable_before_limit, coverage_limit)
    out_of_pocket = claim_amount - approved_payout
    amount_exceeding_limit = max(Decimal("0.00"), payable_before_limit - coverage_limit)

    formula = (
        f"Payout = min(max(0, ${claim_amount} - ${deductible}) * (1 - {coinsurance_pct}%), ${coverage_limit}) "
        f"= ${approved_payout}"
    )

    findings = []
    if claim_amount <= deductible:
        findings.append(
            f"Claim amount (${claim_amount:,.2f}) does not exceed the deductible (${deductible:,.2f}). Payout is $0.00."
        )
    else:
        findings.append(
            f"Claim amount (${claim_amount:,.2f}) exceeds the deductible (${deductible:,.2f}) by ${net_after_deductible:,.2f}."
        )

    if amount_exceeding_limit > 0:
        findings.append(
            f"Payable amount exceeds the coverage limit (${coverage_limit:,.2f}) by ${amount_exceeding_limit:,.2f}. "
            f"Payout is capped at the policy limit (${coverage_limit:,.2f})."
        )
    else:
        findings.append(
            f"Payable amount (${approved_payout:,.2f}) is within the policy coverage limit (${coverage_limit:,.2f})."
        )

    findings.append(f"Total claimant out-of-pocket obligation: ${out_of_pocket:,.2f}.")

    calculated_values = {
        "claim_amount": float(claim_amount),
        "deductible": float(deductible),
        "coverage_limit": float(coverage_limit),
        "coinsurance_pct": float(coinsurance_pct),
        "net_after_deductible": float(net_after_deductible),
        "coinsurance_amt": float(coinsurance_amt),
        "approved_payout": float(approved_payout),
        "out_of_pocket": float(out_of_pocket),
        "amount_exceeding_limit": float(amount_exceeding_limit),
        "exceeds_limit": bool(amount_exceeding_limit > 0)
    }

    return DeterministicResult(
        is_applicable=True,
        status=labels.VERIFIED,
        rule_type="deductible_and_limit",
        formula=formula,
        calculated_values=calculated_values,
        findings=findings
    )


def verify_policy_date_window(
    incident_date: datetime.date,
    policy_start: datetime.date,
    policy_end: datetime.date
) -> DeterministicResult:
    """
    Deterministically check whether an incident date falls within the policy effective period.
    """
    formula = f"{policy_start.isoformat()} <= {incident_date.isoformat()} <= {policy_end.isoformat()}"
    calculated_values = {
        "incident_date": incident_date.isoformat(),
        "policy_start": policy_start.isoformat(),
        "policy_end": policy_end.isoformat(),
        "is_within_window": bool(policy_start <= incident_date <= policy_end)
    }

    if incident_date < policy_start:
        return DeterministicResult(
            is_applicable=True,
            status=labels.CONTRADICTED,
            rule_type="temporal_window",
            formula=formula,
            calculated_values=calculated_values,
            findings=[
                f"Incident date ({incident_date.isoformat()}) occurred BEFORE policy effective start date ({policy_start.isoformat()})."
            ]
        )
    elif incident_date > policy_end:
        return DeterministicResult(
            is_applicable=True,
            status=labels.CONTRADICTED,
            rule_type="temporal_window",
            formula=formula,
            calculated_values=calculated_values,
            findings=[
                f"Incident date ({incident_date.isoformat()}) occurred AFTER policy expiration date ({policy_end.isoformat()})."
            ]
        )
    else:
        return DeterministicResult(
            is_applicable=True,
            status=labels.VERIFIED,
            rule_type="temporal_window",
            formula=formula,
            calculated_values=calculated_values,
            findings=[
                f"Incident date ({incident_date.isoformat()}) falls strictly within the active policy period "
                f"({policy_start.isoformat()} to {policy_end.isoformat()})."
            ]
        )


# ----------------------------------------------------------------------
# Natural Language Claim Deterministic Evaluator
# ----------------------------------------------------------------------

class DeterministicEngine:
    """
    Evaluates claims using deterministic mathematical and logical rules,
    preventing LLM arithmetic hallucination.
    """

    @classmethod
    def evaluate(
        cls,
        claim: str,
        facts: List[Dict[str, Any]],
        chunks: List[Dict[str, Any]]
    ) -> Optional[DeterministicResult]:
        """
        Inspect the claim and source facts/chunks. If the claim contains
        evaluable deterministic assertions (comparisons, limits, dates, sums),
        calculate the exact truth value deterministically.
        """
        claim_lower = claim.casefold()

        # Rule 1: Limit / Deductible Comparison Assertions
        asserts_exceeds = any(w in claim_lower for w in ("exceed", "greater than", "more than", "above", "is over"))
        asserts_within = any(w in claim_lower for w in ("within", "below", "less than", "under", "is under"))
        has_comparison_target = any(w in claim_lower for w in ("limit", "deductible", "cap", "maximum", "threshold"))

        if (asserts_exceeds or asserts_within) and has_comparison_target:
            amounts = extract_all_monetary_amounts(claim)
            ref_type = (
                "limit" if ("limit" in claim_lower or "cap" in claim_lower or "maximum" in claim_lower)
                else "deductible"
            )

            claim_amt = None
            ref_amt = None
            evidence_quote = ""

            if len(amounts) >= 2:
                claim_amt = amounts[0][1]
                ref_amt = amounts[1][1]
            elif len(amounts) == 1:
                claim_amt = amounts[0][1]
                # Search facts and chunks for the reference amount
                for fact in facts:
                    stmt = fact.get("statement", "").casefold()
                    if ref_type in stmt:
                        found_amt = parse_monetary_amount(fact.get("evidence_quote", ""))
                        if found_amt:
                            ref_amt = found_amt
                            evidence_quote = fact.get("evidence_quote", "")
                            break

                if ref_amt is None:
                    for chunk in chunks:
                        text = chunk.get("text", "")
                        if ref_type in text.casefold():
                            found_amt = parse_monetary_amount(text)
                            if found_amt:
                                ref_amt = found_amt
                                evidence_quote = text[:200]
                                break

            if claim_amt is not None and ref_amt is not None:
                is_greater = claim_amt > ref_amt
                is_less = claim_amt < ref_amt
                is_equal = claim_amt == ref_amt
                diff = abs(claim_amt - ref_amt)

                formula = f"${claim_amt:,.2f} vs ${ref_amt:,.2f} ({ref_type})"
                quotes = [evidence_quote] if evidence_quote else []

                if asserts_exceeds:
                    if is_greater:
                        status = labels.VERIFIED
                        finding = (
                            f"Verified by calculation: Claim amount (${claim_amt:,.2f}) strictly exceeds the "
                            f"{ref_type} (${ref_amt:,.2f}) by ${diff:,.2f}."
                        )
                    else:
                        status = labels.CONTRADICTED
                        finding = (
                            f"Contradicted by calculation: Claim amount (${claim_amt:,.2f}) does NOT exceed the "
                            f"{ref_type} (${ref_amt:,.2f}). Difference: ${diff:,.2f}."
                        )
                elif asserts_within:
                    if is_less or is_equal:
                        status = labels.VERIFIED
                        finding = (
                            f"Verified by calculation: Claim amount (${claim_amt:,.2f}) is within the "
                            f"{ref_type} (${ref_amt:,.2f}) (margin: ${diff:,.2f})."
                        )
                    else:
                        status = labels.CONTRADICTED
                        finding = (
                            f"Contradicted by calculation: Claim amount (${claim_amt:,.2f}) exceeds the "
                            f"{ref_type} (${ref_amt:,.2f}) by ${diff:,.2f} and is therefore not within it."
                        )
                else:
                    status = labels.REQUIRES_HUMAN_REVIEW
                    finding = f"Comparison of ${claim_amt:,.2f} against {ref_type} (${ref_amt:,.2f}) requires human review."

                return DeterministicResult(
                    is_applicable=True,
                    status=status,
                    rule_type="numerical_comparison",
                    formula=formula,
                    calculated_values={
                        "claim_amount": float(claim_amt),
                        f"{ref_type}_amount": float(ref_amt),
                        "difference": float(diff),
                        "is_greater": is_greater,
                        "is_less": is_less,
                        "is_equal": is_equal
                    },
                    findings=[finding],
                    evidence_quotes=quotes
                )
            elif claim_amt is not None and ref_amt is None:
                return DeterministicResult(
                    is_applicable=True,
                    status=labels.INSUFFICIENT_EVIDENCE,
                    rule_type="numerical_comparison",
                    findings=[
                        f"Claim asserts a comparison against policy {ref_type}, but no {ref_type} amount "
                        "was identified in the source evidence."
                    ]
                )

        # Rule 2: Date window / coverage period assertion
        date_keywords = ("incident", "loss", "accident", "damage", "occurrence", "event")
        window_keywords = ("within", "before", "after", "outside", "during", "expired", "expiration", "period")
        if any(k in claim_lower for k in date_keywords) and any(w in claim_lower for w in window_keywords):
            date_res = cls._evaluate_date_assertion(claim, facts, chunks)
            if date_res and date_res.is_applicable:
                return date_res

        # Rule 3: Line-item sum / invoice total assertion
        if any(k in claim_lower for k in ("sum of", "total of", "equals the sum", "matches the sum", "discrepancy")):
            sum_result = cls._evaluate_summation_assertion(claim, facts, chunks)
            if sum_result and sum_result.is_applicable:
                return sum_result

        return None

    @classmethod
    def _evaluate_limit_or_deductible_assertion(
        cls,
        claim: str,
        match: re.Match,
        facts: List[Dict[str, Any]],
        chunks: List[Dict[str, Any]]
    ) -> DeterministicResult:
        claim_amt_str = match.group(1).replace(",", "")
        operator = match.group(2).strip()
        ref_type = match.group(3).strip()
        explicit_ref_val = match.group(4)

        try:
            claim_amt = Decimal(claim_amt_str)
        except Exception:
            return DeterministicResult(is_applicable=False)

        ref_amt = None
        evidence_quote = ""
        if explicit_ref_val:
            try:
                ref_amt = Decimal(explicit_ref_val.replace(",", ""))
            except Exception:
                ref_amt = None

        if ref_amt is None:
            # Search facts / chunks for limit or deductible
            for fact in facts:
                stmt = fact.get("statement", "").casefold()
                if ref_type in stmt:
                    found_amt = parse_monetary_amount(fact.get("evidence_quote", ""))
                    if found_amt:
                        ref_amt = found_amt
                        evidence_quote = fact.get("evidence_quote", "")
                        break

            if ref_amt is None:
                for chunk in chunks:
                    text = chunk.get("text", "")
                    if ref_type in text.casefold():
                        found_amt = parse_monetary_amount(text)
                        if found_amt:
                            ref_amt = found_amt
                            evidence_quote = text[:200]
                            break

        if ref_amt is None:
            return DeterministicResult(
                is_applicable=True,
                status=labels.INSUFFICIENT_EVIDENCE,
                rule_type="numerical_comparison",
                findings=[
                    f"Claim asserts a comparison against policy {ref_type}, but no {ref_type} amount "
                    "was identified in the source evidence."
                ]
            )

        # Evaluate comparison
        is_greater = claim_amt > ref_amt
        is_less = claim_amt < ref_amt
        is_equal = claim_amt == ref_amt

        asserts_exceeds = any(w in operator for w in ("exceed", "greater", "more", "above"))
        asserts_within = any(w in operator for w in ("within", "below", "less", "under"))

        formula = f"${claim_amt} {'vs'} ${ref_amt} ({ref_type})"
        quotes = [evidence_quote] if evidence_quote else []

        if asserts_exceeds:
            if is_greater:
                status = labels.VERIFIED
                finding = f"Claim amount (${claim_amt:,.2f}) strictly exceeds the {ref_type} (${ref_amt:,.2f})."
            else:
                status = labels.CONTRADICTED
                finding = (
                    f"Assertion contradicted: Claim amount (${claim_amt:,.2f}) does NOT exceed the "
                    f"{ref_type} (${ref_amt:,.2f})."
                )
        elif asserts_within:
            if is_less or is_equal:
                status = labels.VERIFIED
                finding = f"Claim amount (${claim_amt:,.2f}) is within the {ref_type} (${ref_amt:,.2f})."
            else:
                status = labels.CONTRADICTED
                finding = (
                    f"Assertion contradicted: Claim amount (${claim_amt:,.2f}) exceeds the {ref_type} "
                    f"(${ref_amt:,.2f}) and is not within it."
                )
        else:
            status = labels.REQUIRES_HUMAN_REVIEW
            finding = f"Comparison of ${claim_amt:,.2f} against {ref_type} (${ref_amt:,.2f}) requires interpretation."

        return DeterministicResult(
            is_applicable=True,
            status=status,
            rule_type="numerical_comparison",
            formula=formula,
            calculated_values={
                "claim_amount": float(claim_amt),
                f"{ref_type}_amount": float(ref_amt),
                "is_greater": is_greater,
                "is_less": is_less,
                "is_equal": is_equal
            },
            findings=[finding],
            evidence_quotes=quotes
        )

    @classmethod
    def _evaluate_date_assertion(
        cls,
        claim: str,
        facts: List[Dict[str, Any]],
        chunks: List[Dict[str, Any]]
    ) -> DeterministicResult:
        # Extract incident date from claim or facts
        dates_in_claim = extract_all_dates(claim)
        incident_date = dates_in_claim[0][1] if dates_in_claim else None

        # Search for policy start and end dates in facts / chunks
        all_dates = []
        for fact in facts:
            quote = fact.get("evidence_quote", "")
            d = extract_all_dates(quote)
            all_dates.extend([item[1] for item in d])

        if len(all_dates) < 2:
            for chunk in chunks:
                d = extract_all_dates(chunk.get("text", ""))
                all_dates.extend([item[1] for item in d])

        sorted_dates = sorted(set(all_dates))
        if incident_date is None:
            if sorted_dates:
                incident_date = sorted_dates[-1]  # candidate incident
            else:
                return DeterministicResult(
                    is_applicable=True,
                    status=labels.INSUFFICIENT_EVIDENCE,
                    rule_type="temporal_window",
                    findings=["No incident date could be parsed to verify the temporal window."]
                )

        # We need at least policy start and policy end
        policy_dates = [d for d in sorted_dates if d != incident_date]
        if len(policy_dates) < 2:
            return DeterministicResult(
                is_applicable=True,
                status=labels.INSUFFICIENT_EVIDENCE,
                rule_type="temporal_window",
                findings=["Insufficient policy date boundaries (inception/expiration) found in evidence."]
            )

        policy_start = policy_dates[0]
        policy_end = policy_dates[-1]

        result = verify_policy_date_window(incident_date, policy_start, policy_end)
        # Check claim intention
        claim_lower = claim.casefold()
        if "within" in claim_lower or "during" in claim_lower:
            # Result is already evaluated
            return result
        elif "after" in claim_lower or "expired" in claim_lower:
            if incident_date > policy_end:
                result.status = labels.VERIFIED
                result.findings.append("Verified: Incident indeed occurred after policy expiration.")
            else:
                result.status = labels.CONTRADICTED
                result.findings.append("Contradicted: Incident occurred before policy expiration.")
            return result

        return result

    @classmethod
    def _evaluate_summation_assertion(
        cls,
        claim: str,
        facts: List[Dict[str, Any]],
        chunks: List[Dict[str, Any]]
    ) -> Optional[DeterministicResult]:
        amounts = extract_all_monetary_amounts(claim)
        if len(amounts) >= 3:
            # Claim might list line items and total: e.g. "Total $4,500 = $2,000 + $2,200 + $300"
            max_amt = max(a[1] for a in amounts)
            line_items = [(f"Item {i}", a[1]) for i, a in enumerate(amounts) if a[1] != max_amt]
            if line_items:
                return verify_line_item_summation(line_items, max_amt)
        return None
