import json
import re
from datetime import date
from decimal import Decimal

from .config import PROJECT_ROOT
from .deterministic_engine import (
    parse_date,
    verify_line_item_summation,
    verify_policy_date_window,
)


CHECKS_PATH = PROJECT_ROOT / "policies" / "mandatory_checks.json"
STATUSES = {"VERIFIED": "passed", "CONTRADICTED": "failed"}


def run_checks(bundle, store):
    results = []
    for check in json.loads(CHECKS_PATH.read_text(encoding="utf-8")):
        if check["check_type"] == "manual":
            status, reason = "manual", "A reviewer must confirm this."
        elif check["id"] in CHECKS:
            status, reason = CHECKS[check["id"]](bundle, store)
        else:
            status, reason = "skipped", "This check is not implemented."
        results.append({
            "id": check["id"],
            "description": check["description"],
            "status": status,
            "reason": reason
        })
    return results


def _selected_policy(bundle):
    for policy in bundle["documents"]["policy"]:
        if policy["id"] == bundle["selected_policy_document_id"]:
            return policy
    return None


def check_policy_selected(bundle, store):
    policy = _selected_policy(bundle)
    if policy is None:
        return "failed", "No policy version is selected for this bundle."
    return "passed", f"{policy['filename']} is the selected policy."


def check_incident_date(bundle, store):
    policy = _selected_policy(bundle)
    if policy is None:
        return "skipped", "No policy version is selected for this bundle."
    for field in ("effective_from", "effective_to"):
        if not policy[field]:
            return "skipped", f"The selected policy has no {field} date."
    if not bundle["documents"]["claim_form"]:
        return "skipped", "The bundle has no claim form."

    dates = set()
    for document in bundle["documents"]["claim_form"]:
        dates |= _incident_dates(store.get_document_knowledge(document["id"])["entities"])
    if not dates:
        return "skipped", "No incident date was found in the claim form's extracted data."
    if len(dates) > 1:
        found = ", ".join(day.isoformat() for day in sorted(dates))
        return "skipped", f"The claim form has conflicting incident dates: {found}."

    result = verify_policy_date_window(
        dates.pop(),
        date.fromisoformat(policy["effective_from"]),
        date.fromisoformat(policy["effective_to"])
    )
    return STATUSES.get(result.status, "skipped"), " ".join(result.findings)


def _incident_dates(entities):
    # Only accept a date that directly follows an incident word, so that
    # report or signature dates are not mistaken for the incident date.
    dates = set()
    for entity in entities:
        day = parse_date(entity["name"]) if entity["entity_type"] == "temporal" else None
        if day is None:
            continue
        match = re.search(
            r"\b(?:incident|loss|accident|occurrence|occurred)\b([^.\d]{0,40})" + re.escape(entity["name"]),
            entity["evidence_quote"],
            re.IGNORECASE
        )
        if match and not re.search(r"report|filed|notif|signed", match.group(1), re.IGNORECASE):
            dates.add(day)
    return dates


def check_estimate_total(bundle, store):
    estimates = bundle["documents"]["estimate"]
    if not estimates:
        return "skipped", "The bundle has no estimate."
    results = [(document, *_check_estimate(document["id"], store)) for document in estimates]
    statuses = [status for _, status, _ in results]
    status = next(item for item in ("failed", "skipped", "passed") if item in statuses)
    return status, " ".join(f"{document['filename']}: {reason}" for document, _, reason in results)


def _check_estimate(document_id, store):
    facts = [
        fact for fact in store.get_document_knowledge(document_id)["facts"]
        if fact["category"] == "financial"
    ]
    if not facts:
        return "skipped", "No amounts were found in the extracted facts."
    text = "\n".join(chunk["text"] for chunk in store.get_chunks(document_id))
    if re.search(r"sub[\s-]?total", text, re.IGNORECASE):
        return "skipped", "The estimate has a subtotal, so its line items cannot be separated reliably."

    totals, line_items, numbers = [], [], set()
    for fact in facts:
        number = re.search(r"\d[\d,]*(?:\.\d+)?", fact["statement"]).group(0)
        numbers.add(number)
        # Facts keep one entry per distinct amount, so a repeated amount would be undercounted.
        if len(re.findall(rf"(?<![\d.,]){re.escape(number)}(?!\d|[.,]\d)", text)) > 1:
            return "skipped", f"The amount {number} appears more than once, so the facts cannot be summed reliably."
        amount = Decimal(number.replace(",", ""))
        is_total = re.search(
            rf"\btotal\b[^\d.]{{0,30}}{re.escape(number)}(?!\d|[.,]\d)",
            fact["evidence_quote"],
            re.IGNORECASE
        )
        if is_total:
            totals.append(amount)
        else:
            line_items.append((fact["evidence_quote"], amount))

    written = set(re.findall(r"(?<![\d.,])\d[\d,]*\.\d{2}(?!\d)", text))
    if written - numbers:
        return "skipped", "Some amounts in the estimate are missing from the extracted facts."
    if len(totals) != 1:
        found = "No estimate total was" if not totals else "More than one total was"
        return "skipped", f"{found} found in the extracted facts."
    if not line_items:
        return "skipped", "No line item amounts were found in the extracted facts."
    result = verify_line_item_summation(line_items, totals[0])
    return STATUSES.get(result.status, "skipped"), " ".join(result.findings)


CHECKS = {
    "MC-01": check_policy_selected,
    "MC-02": check_incident_date,
    "MC-03": check_estimate_total
}
