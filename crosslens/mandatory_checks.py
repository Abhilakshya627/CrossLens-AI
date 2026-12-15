import json
import re
from datetime import date
from decimal import Decimal

from . import labels
from .config import PROJECT_ROOT
from .deterministic_engine import (
    parse_date,
    verify_line_item_summation,
    verify_policy_date_window,
)
from .estimates import chunk_source, estimate_total, is_table, read_rows


CHECKS_PATH = PROJECT_ROOT / "policies" / "mandatory_checks.json"
STATUSES = {labels.VERIFIED: "passed", labels.CONTRADICTED: "failed"}


def run_checks(bundle, service):
    results = []
    for check in json.loads(CHECKS_PATH.read_text(encoding="utf-8")):
        if check["check_type"] == "manual":
            result = _result("manual", "A reviewer must confirm this.")
        elif check["id"] in CHECKS:
            result = CHECKS[check["id"]](bundle, service)
        else:
            result = _result("skipped", "This check is not implemented.")
        results.append({"id": check["id"], "description": check["description"], **result})
    return results


def _result(status, reason, formula=None, inputs=None, sources=()):
    return {
        "status": status,
        "reason": reason,
        "formula": formula,
        "inputs": inputs or {},
        "sources": list(sources)
    }


def _engine_result(result, sources):
    return _result(
        STATUSES.get(result.status, "skipped"),
        " ".join(result.findings),
        result.formula or None,
        result.calculated_values,
        sources
    )


def selected_policy(bundle):
    for policy in bundle["documents"]["policy"]:
        if policy["id"] == bundle["selected_policy_document_id"]:
            return policy
    return None


def policy_window_source(policy):
    return {
        "document_id": policy["id"],
        "page": None,
        "field": "effective_from, effective_to",
        "quote": f"Recorded policy dates: {policy['effective_from']} to {policy['effective_to']}"
    }


def check_policy_selected(bundle, service):
    policy = selected_policy(bundle)
    if policy is None:
        return _result("failed", "No policy version is selected for this bundle.")
    return _result(
        "passed",
        f"{policy['filename']} is the selected policy.",
        inputs={"selected_policy_document_id": policy["id"]},
        sources=[{"document_id": policy["id"], "page": None, "quote": policy["filename"]}]
    )


def check_incident_date(bundle, service):
    policy = selected_policy(bundle)
    if policy is None:
        return _result("skipped", "No policy version is selected for this bundle.")
    for field in ("effective_from", "effective_to"):
        if not policy[field]:
            return _result("skipped", f"The selected policy has no {field} date.")
    if not bundle["documents"]["claim_form"]:
        return _result("skipped", "The bundle has no claim form.")

    dates = incident_dates(bundle, service)
    if not dates:
        return _result("skipped", "No incident date was found in the claim form's extracted data.")
    if len(dates) > 1:
        found = ", ".join(day.isoformat() for day in sorted(dates))
        return _result(
            "skipped", f"The claim form has conflicting incident dates: {found}.",
            sources=dates.values()
        )
    day, source = dates.popitem()
    result = verify_policy_date_window(
        day, date.fromisoformat(policy["effective_from"]), date.fromisoformat(policy["effective_to"])
    )
    return _engine_result(result, [source, policy_window_source(policy)])


def incident_dates(bundle, service):
    """Map each incident date on the claim forms to the passage it came from."""
    dates = {}
    for document in bundle["documents"]["claim_form"]:
        entities = service.store.get_document_knowledge(document["id"])["entities"]
        chunks = {chunk["id"]: chunk for chunk in service.store.get_chunks(document["id"])}
        for day, entity in _incident_dates(entities).items():
            chunk = chunks[entity["chunk_id"]]
            match = re.search(re.escape(entity["name"]), chunk["text"])
            dates.setdefault(day, chunk_source(chunk, match))
    return dates


def _incident_dates(entities):
    # Only accept a date that directly follows an incident word, so that
    # report or signature dates are not mistaken for the incident date.
    dates = {}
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
            dates.setdefault(day, entity)
    return dates


def check_estimate_total(bundle, service):
    estimates = bundle["documents"]["estimate"]
    if not estimates:
        return _result("skipped", "The bundle has no estimate.")
    results = [(document, _check_estimate(document, service)) for document in estimates]
    statuses = [result["status"] for _, result in results]
    return _result(
        next(item for item in ("failed", "skipped", "passed") if item in statuses),
        " ".join(f"{document['filename']}: {result['reason']}" for document, result in results),
        "; ".join(result["formula"] for _, result in results if result["formula"]) or None,
        {document["id"]: result["inputs"] for document, result in results if result["inputs"]},
        [source for _, result in results for source in result["sources"]]
    )


def _check_estimate(document, service):
    if is_table(document):
        status, reason, result = _check_table(document, service)
    else:
        status, reason, result = _check_text(document["id"], service.store)
    _, source, _ = estimate_total(document, service)
    sources = [source] if source else []
    return _engine_result(result, sources) if result else _result(status, reason, sources=sources)


def _check_table(document, service):
    table = service.get_document(document["id"])["pages"][0]["tables"][0]
    lines, _, reason = read_rows(table)
    if reason:
        return "skipped", reason, None
    total, _, reason = estimate_total(document, service)
    if reason:
        return "skipped", f"The estimate {reason}.", None
    unreadable = [line["description"] for line in lines if line["amount"] is None]
    if unreadable:
        return "skipped", f"No line amount could be read for: {', '.join(unreadable)}.", None
    return None, None, verify_line_item_summation(
        [(line["description"], line["amount"]) for line in lines], total
    )


def _check_text(document_id, store):
    facts = [
        fact for fact in store.get_document_knowledge(document_id)["facts"]
        if fact["category"] == "financial"
    ]
    if not facts:
        return "skipped", "No amounts were found in the extracted facts.", None
    text = "\n".join(chunk["text"] for chunk in store.get_chunks(document_id))
    if re.search(r"sub[\s-]?total", text, re.IGNORECASE):
        return "skipped", "The estimate has a subtotal, so its line items cannot be separated reliably.", None

    totals, line_items, numbers = [], [], set()
    for fact in facts:
        number = re.search(r"\d[\d,]*(?:\.\d+)?", fact["statement"]).group(0)
        numbers.add(number)
        # Facts keep one entry per distinct amount, so a repeated amount would be undercounted.
        if len(re.findall(rf"(?<![\d.,]){re.escape(number)}(?!\d|[.,]\d)", text)) > 1:
            return "skipped", f"The amount {number} appears more than once, so the facts cannot be summed reliably.", None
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
        return "skipped", "Some amounts in the estimate are missing from the extracted facts.", None
    if len(totals) != 1:
        found = "No estimate total was" if not totals else "More than one total was"
        return "skipped", f"{found} found in the extracted facts.", None
    if not line_items:
        return "skipped", "No line item amounts were found in the extracted facts.", None
    return None, None, verify_line_item_summation(line_items, totals[0])


CHECKS = {
    "MC-01": check_policy_selected,
    "MC-02": check_incident_date,
    "MC-03": check_estimate_total
}
