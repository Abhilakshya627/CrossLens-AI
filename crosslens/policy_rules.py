import json
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


TEXT_FIELDS = ("policy_id", "policy_name", "version", "currency")
DATE_FIELDS = ("effective_from", "effective_to")
DECIMAL_FIELDS = ("deductible", "coinsurance_pct", "coverage_limit")


def load_mock_policies(directory):
    policies = []
    for path in sorted(Path(directory).glob("*.json")):
        try:
            policy = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError(f"{path.name}: not valid JSON ({error}).") from error
        validate_policy(policy, path.name)
        policies.append(policy)
    return policies


def validate_policy(policy, source="policy"):
    if not isinstance(policy, dict):
        raise ValueError(f"{source}: the policy must be a JSON object.")
    for field in (*TEXT_FIELDS, *DATE_FIELDS, *DECIMAL_FIELDS, "exclusions"):
        if field not in policy:
            raise ValueError(f"{source}: missing field '{field}'.")

    for field in TEXT_FIELDS:
        if not isinstance(policy[field], str) or not policy[field].strip():
            raise ValueError(f"{source}: {field} must be a non-empty string.")
    if policy["currency"] != "USD":
        raise ValueError(f"{source}: currency must be USD.")

    start, end = (_parse_date(policy[field], field, source) for field in DATE_FIELDS)
    if start >= end:
        raise ValueError(f"{source}: effective_from must be before effective_to.")

    deductible, coinsurance, limit = (
        _parse_decimal(policy[field], field, source) for field in DECIMAL_FIELDS
    )
    if deductible < 0:
        raise ValueError(f"{source}: deductible cannot be negative.")
    if not 0 <= coinsurance <= 100:
        raise ValueError(f"{source}: coinsurance_pct must be between 0 and 100.")
    if limit <= 0:
        raise ValueError(f"{source}: coverage_limit must be greater than 0.")

    exclusions = policy["exclusions"]
    if not isinstance(exclusions, list) or not all(
        isinstance(item, str) and item.strip() for item in exclusions
    ):
        raise ValueError(f"{source}: exclusions must be a list of non-empty strings.")


def _parse_date(value, field, source):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        day = None
    if day is None or day.isoformat() != value:
        raise ValueError(f"{source}: {field} must be a valid date in YYYY-MM-DD format.")
    return day


def _parse_decimal(value, field, source):
    try:
        number = Decimal(value) if isinstance(value, str) else None
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite():
        raise ValueError(f"{source}: {field} must be a decimal number written as a string.")
    return number
