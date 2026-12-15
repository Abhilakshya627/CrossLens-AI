import re
import uuid
from decimal import Decimal

from . import labels
from .estimates import chunk_source, estimate_total, is_table
from .mandatory_checks import incident_dates, run_checks, selected_policy


IDENTIFIERS = {
    "claim number": r"\bclaim\s*(?:number|no\b\.?|id\b|#)",
    "policy number": r"\bpolicy\s*(?:number|no\b\.?|id\b|#)"
}
ID_VALUE = r"[\s:#|]*([A-Z0-9._/-]*\d[A-Z0-9._/-]*(?: \d+\b(?![-/.]\d))*)"
CLAIMED_AMOUNT = re.compile(
    r"\b(?:claimed amount|claim amount|amount claimed|total claimed)\b"
    r"(?:\s*\(\w+\))?\s*(?:of|is|was)?[\s:|=]*(?:\$|USD)?\s*(\d[\d,]*(?:\.\d{1,2})?)(?![/-]?\d)",
    re.IGNORECASE
)
EXCLUSION_WORDS = re.compile(r"does not cover|excluded|not liable|no coverage", re.IGNORECASE)
CHECK_LABELS = {
    "passed": labels.VERIFIED,
    "failed": labels.CONTRADICTED,
    "skipped": labels.INSUFFICIENT_EVIDENCE,
    "manual": labels.REQUIRES_HUMAN_REVIEW
}


def analyze_bundle(bundle, service):
    """Compare the bundle's documents. Returns the links and findings to store."""
    links, findings = [], []
    _identifiers(bundle, service, links, findings)
    _checks(bundle, service, links, findings)
    _amounts(bundle, service, links, findings)
    _estimate_lines(bundle, service, links, findings)
    _exclusions(bundle, service, links, findings)
    _missing(bundle, service, findings)
    return links, findings


def _link(links, link_type, source_a, source_b, value, status):
    link = {
        "id": uuid.uuid4().hex,
        "link_type": link_type,
        "source_a": source_a,
        "source_b": source_b,
        "value": value,
        "status": status
    }
    links.append(link)
    return link["id"]


def _finding(findings, kind, label, summary, sources=(), formula=None, inputs=None, link_ids=()):
    findings.append({
        "id": uuid.uuid4().hex,
        "kind": kind,
        "label": label,
        "summary": summary,
        "sources": list(sources),
        "formula": formula,
        "inputs": inputs or {},
        "link_ids": list(link_ids)
    })


def _find_values(documents, pattern, service):
    """Map each distinct value to the first passage that states it."""
    values = {}
    for document in documents:
        for chunk in service.store.get_chunks(document["id"]):
            for match in re.finditer(pattern, chunk["text"], re.IGNORECASE):
                values.setdefault(match.group(1).strip("-/._").upper(), chunk_source(chunk, match))
    return values


def _find_identifier(documents, name, service):
    values = _find_values(documents, IDENTIFIERS[name] + ID_VALUE, service)
    for document in filter(is_table, documents):
        table = service.get_document(document["id"])["pages"][0]["tables"][0]
        for column in table["columns"]:
            if not re.fullmatch(IDENTIFIERS[name], column.strip(), re.IGNORECASE):
                continue
            for number, row in enumerate(table["rows"], 1):
                if row[column].strip():
                    values.setdefault(row[column].strip().upper(), {
                        "document_id": document["id"],
                        "page": 1,
                        "row": number,
                        "quote": f"{column}: {row[column].strip()}"
                    })
    return values


def _identifiers(bundle, service, links, findings):
    documents = bundle["documents"]
    policy = selected_policy(bundle)
    for name in IDENTIFIERS:
        claim = _find_identifier(documents["claim_form"], name, service)
        if len(claim) > 1:
            _finding(
                findings, "identifier", labels.REQUIRES_HUMAN_REVIEW,
                f"The claim form states more than one {name}: {', '.join(claim)}.", claim.values()
            )
        if len(claim) != 1:
            continue
        value, source = next(iter(claim.items()))
        for document in ([policy] if policy else []) + documents["estimate"]:
            others = _find_identifier([document], name, service)
            if not others and name == "policy number" and document is policy:
                _finding(
                    findings, "identifier", labels.INSUFFICIENT_EVIDENCE,
                    f"{document['filename']} states no policy number to compare with {value}.", [source]
                )
            if len(others) > 1:
                _finding(
                    findings, "identifier", labels.REQUIRES_HUMAN_REVIEW,
                    f"{document['filename']} states more than one {name}: {', '.join(others)}.",
                    [source, *others.values()]
                )
            if len(others) != 1:
                continue
            other, other_source = next(iter(others.items()))
            matches = other == value
            status = labels.VERIFIED if matches else labels.CONTRADICTED
            link_id = _link(links, "identifier", source, other_source, value, status)
            _finding(
                findings, "identifier", status,
                f"The claim form's {name} {value} "
                + (f"matches {document['filename']}." if matches
                   else f"does not match {other} in {document['filename']}."),
                [source, other_source],
                inputs={"claim_form": value, "other_document": other},
                link_ids=[link_id]
            )


def _checks(bundle, service, links, findings):
    for check in run_checks(bundle, service):
        label = CHECK_LABELS[check["status"]]
        link_ids = []
        if check["id"] == "MC-02" and check["formula"]:
            link_ids.append(_link(
                links, "date", *check["sources"], check["inputs"]["incident_date"], label
            ))
        text = check["description"] if check["status"] == "manual" else check["reason"]
        _finding(
            findings, "mandatory_check", label, f"{check['id']}: {text}",
            check["sources"], check["formula"], check["inputs"], link_ids
        )


def _amounts(bundle, service, links, findings):
    claim_forms, estimates = bundle["documents"]["claim_form"], bundle["documents"]["estimate"]
    if not claim_forms or not estimates:
        return
    claimed = {}
    for text, source in _find_values(claim_forms, CLAIMED_AMOUNT.pattern, service).items():
        claimed.setdefault(_money(text), source)
    if len(claimed) != 1:
        _finding(
            findings, "amount", labels.REQUIRES_HUMAN_REVIEW if claimed else labels.INSUFFICIENT_EVIDENCE,
            "The claim form states more than one claimed amount." if claimed
            else "Claimed amount missing: the claim form states no claimed amount.",
            claimed.values()
        )
        return
    amount, source = claimed.popitem()
    if len(estimates) > 1:
        _finding(
            findings, "amount", labels.REQUIRES_HUMAN_REVIEW,
            f"The claimed amount of ${amount:,.2f} must be compared by hand because the bundle has "
            "more than one estimate.", [source]
        )
        return
    total, total_source, _ = estimate_total(estimates[0], service)
    if total is None:
        return
    difference = amount - total
    status = labels.CONTRADICTED if difference else labels.VERIFIED
    link_id = _link(links, "amount", source, total_source, f"${amount:,.2f}", status)
    _finding(
        findings, "amount", status,
        f"The claimed amount of ${amount:,.2f} "
        + (f"differs from the estimate total of ${total:,.2f}." if difference
           else "matches the estimate total."),
        [source, total_source],
        f"${amount:,.2f} - ${total:,.2f} = ${difference:,.2f}",
        {"claimed_amount": str(amount), "estimate_total": str(total), "difference": str(difference)},
        [link_id]
    )


def _money(text):
    return Decimal(text.replace(",", "")).quantize(Decimal("0.01"))


def _estimate_lines(bundle, service, links, findings):
    result = service.link_evidence(bundle["id"])
    for line in result["lines"]:
        source = _line_source(line)
        sources, link_ids = [source], []
        for photo in line["photos"]:
            photo_source = {
                "document_id": photo["document_id"],
                "page": 1,
                "image_id": photo["image_id"],
                "quote": f"{photo['part_raw']}: damage {photo['damage']}"
                + (f", {photo['damage_description']}" if photo["damage_description"] else "")
            }
            sources.append(photo_source)
            link_ids.append(_link(
                links, "estimate_photo", source, photo_source, line["description"],
                service.photo_evidence_label([photo])
            ))
        _finding(
            findings, "estimate_line", line["status"],
            f'Estimate line "{line["description"]}": ' + {
                labels.VERIFIED: "a photo shows this part with damage.",
                labels.REQUIRES_HUMAN_REVIEW: "a photo shows this part, but no clear damage was reported."
            }.get(line["status"], "no analyzed photo shows this part."),
            sources, link_ids=link_ids
        )
    if bundle["documents"]["estimate"]:
        for reason in result["reasons"]:
            _finding(findings, "estimate_line", labels.INSUFFICIENT_EVIDENCE, reason)


def _line_source(line):
    return {
        "document_id": line["estimate_document_id"],
        "page": 1,
        "row": line["line_number"],
        "quote": line["quote"]
    }


def _exclusions(bundle, service, links, findings):
    policy = selected_policy(bundle)
    if policy is None:
        return
    lines = service.link_evidence(bundle["id"])["lines"]
    for text, source in find_exclusions(policy, service):
        words = f" {re.sub(r'[^a-z0-9]+', ' ', text.lower()).strip()} "
        for line in lines:
            names = {line["part_normalized"], re.sub(r"[^a-z0-9]+", " ", line["description"].lower()).strip()}
            if not any(name and f" {name} " in words for name in names):
                continue
            line_source = _line_source(line)
            link_id = _link(
                links, "exclusion", source, line_source, line["description"], labels.REQUIRES_HUMAN_REVIEW
            )
            _finding(
                findings, "exclusion", labels.REQUIRES_HUMAN_REVIEW,
                f'The policy exclusion "{text}" may apply to the estimate line "{line["description"]}".',
                [source, line_source], link_ids=[link_id]
            )


def find_exclusions(policy, service):
    """List (text, source) for items under an Exclusions heading and for excluding sentences."""
    found = {}
    for chunk in service.store.get_chunks(policy["id"]):
        in_list = False
        for match in re.finditer(r"[^\n]+", chunk["text"]):
            text = match.group(0).strip()
            heading = re.match(r"(?:[\d.]+\s*)?exclusions?\s*(?::|$)", text, re.IGNORECASE)
            bullet = re.match(r"(?:[-*\u2022]|\d+[.)])\s+", text)
            if heading:
                in_list = True
                items = re.split(r"[,;]", text[heading.end():])
            elif in_list and bullet:
                items = [text[bullet.end():]]
            else:
                in_list = False
                items = [s for s in re.split(r"(?<=[.!?])\s+", text) if EXCLUSION_WORDS.search(s)]
            for item in items:
                if item.strip(" ."):
                    found.setdefault(item.strip(" ."), chunk_source(chunk, match))
    return list(found.items())


def _missing(bundle, service, findings):
    documents = bundle["documents"]

    def missing(name, reason):
        _finding(findings, "missing", labels.INSUFFICIENT_EVIDENCE, f"{name} missing: {reason}")

    if not documents["claim_form"]:
        missing("Claim form", "the bundle has no claim form.")
    if selected_policy(bundle) is None:
        missing("Selected policy", "no policy version is selected for this bundle.")
    if not documents["estimate"]:
        missing("Estimate", "the bundle has no estimate.")
    if not documents["photo"]:
        missing("Photo", "the bundle has no photo.")
    for name in IDENTIFIERS:
        if not _find_identifier(documents["claim_form"], name, service):
            missing(name.capitalize(), f"no {name} was found on a claim form.")
    if not incident_dates(bundle, service):
        missing("Incident date", "no incident date was found on a claim form.")
    if not documents["estimate"]:
        missing("Estimate total", "the bundle has no estimate.")
    for document in documents["estimate"]:
        _, _, reason = estimate_total(document, service)
        if reason:
            missing("Estimate total", f"{document['filename']} {reason}.")
