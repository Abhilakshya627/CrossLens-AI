import re
from decimal import Decimal, InvalidOperation


NAME_COLUMNS = ("description", "item", "part")
AMOUNT_COLUMNS = ("line total", "amount", "total", "cost", "price")
QUANTITY_COLUMNS = ("qty", "quantity")
TOTAL_ROW = re.compile(r"(grand |estimate )?total( due| amount)?:?", re.IGNORECASE)
SUBTOTAL_ROW = re.compile(r"sub[\s-]?total:?", re.IGNORECASE)
TAX_ROW = re.compile(r"(sales )?(tax|vat|gst)\b.*", re.IGNORECASE)
TOTAL_TEXT = re.compile(
    r"(?<!sub-)(?<!sub )\btotal\b[^\d$\n]{0,30}(?:\$\s*(\d[\d,]*(?:\.\d{1,2})?)|(\d[\d,]*\.\d{2}))",
    re.IGNORECASE
)


def is_table(document):
    return document["metadata"].get("format") in ("csv", "tsv")


def read_rows(table):
    """Split a CSV/TSV estimate into part lines and total rows. Returns (lines, totals, reason)."""
    columns = {column.casefold(): column for column in table["columns"]}
    name_column = _first(columns, NAME_COLUMNS)
    if name_column is None:
        return [], [], "No description, item or part column was found."
    amount_column = _first(columns, AMOUNT_COLUMNS)
    quantity_column = _first(columns, QUANTITY_COLUMNS)

    lines, totals = [], []
    for number, row in enumerate(table["rows"], 1):
        name = row[name_column].strip()
        if not name or SUBTOTAL_ROW.fullmatch(name):
            continue
        entry = {
            "line_number": number,
            "description": name,
            "amount": _amount(row[amount_column]) if amount_column else None,
            "quantity": row[quantity_column].strip() if quantity_column else "",
            "quote": " | ".join(value for value in row.values() if value)
        }
        (totals if TOTAL_ROW.fullmatch(name) else lines).append(entry)
    # A unit price times a quantity is not the line's amount.
    if amount_column and amount_column.casefold() in ("cost", "price"):
        for entry in lines:
            if entry["quantity"] not in ("", "1", "1.0"):
                entry["amount"] = None
    return lines, totals, None if lines else "The estimate has no line items."


def estimate_total(document, service):
    """Find the estimate's stated total. Returns (total, source, reason)."""
    found = {}
    if is_table(document):
        table = service.get_document(document["id"])["pages"][0]["tables"][0]
        for entry in read_rows(table)[1]:
            if entry["amount"] is not None:
                found.setdefault(entry["amount"], {
                    "document_id": document["id"],
                    "page": 1,
                    "row": entry["line_number"],
                    "quote": entry["quote"]
                })
    else:
        for chunk in service.store.get_chunks(document["id"]):
            for match in TOTAL_TEXT.finditer(chunk["text"]):
                amount = _amount(match.group(1) or match.group(2))
                found.setdefault(amount, chunk_source(chunk, match))
    if len(found) != 1:
        return None, None, "has no stated total" if not found else "has more than one total"
    total, source = found.popitem()
    return total, source, None


def chunk_source(chunk, match):
    text = chunk["text"]
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    return {
        "document_id": chunk["document_id"],
        "page": chunk["page_start"],
        "chunk_id": chunk["id"],
        "quote": text[start:end if end != -1 else len(text)].strip()[:300]
    }


def _first(columns, names):
    return next((columns[name] for name in names if name in columns), None)


def _amount(text):
    try:
        value = Decimal(re.sub(r"[$,\s]|USD", "", text))
    except InvalidOperation:
        return None
    return value.quantize(Decimal("0.01")) if value.is_finite() else None
