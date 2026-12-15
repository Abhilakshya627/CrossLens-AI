import json
import re

from .config import PROJECT_ROOT


SYNONYMS_PATH = PROJECT_ROOT / "policies" / "part_synonyms.json"
DAMAGE_VALUES = ("yes", "no", "unclear", "not_assessed")
KEYS = ("part", "visible", "damage", "damage_description", "visibility_limit")

PROMPT_VERSION = "photo-observations-v1"
PROMPT = """Look at this photo for an insurance claim and report what it shows.
Return JSON only: a list of objects, one per part, each with exactly these keys:
- "part": short common name of the part, for example "front bumper"
- "visible": true if you can see the part in this photo, false if you cannot
- "damage": "yes", "no" or "unclear" for a visible part, "not_assessed" for a part you cannot see
- "damage_description": short description of the damage, or null
- "visibility_limit": what stops you seeing the part clearly, or null
List only parts you can name. If a part is hidden, out of frame or too blurred to see, set
"visible" to false and say why in "visibility_limit". Never guess about a part you cannot see.
If you cannot name any part, return []."""


def normalize_part(name):
    words = re.sub(r"[\W_]+", " ", name.lower()).strip()
    synonyms = json.loads(SYNONYMS_PATH.read_text(encoding="utf-8"))
    return synonyms.get(words, words)


def validate_observations(text):
    """Turn the model's raw JSON reply into a list of observations ready to store."""
    fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", text, re.DOTALL)
    try:
        items = json.loads(fenced.group(1) if fenced else text)
    except ValueError as error:
        raise ValueError(f"The model did not return valid JSON: {error}") from error
    if not isinstance(items, list):
        raise ValueError("The model must return a JSON list of observations.")
    if not items:
        return [{
            "part_raw": "",
            "part_normalized": "",
            "visible": 0,
            "damage": "not_assessed",
            "damage_description": None,
            "visibility_limit": "The model could not name any part in this photo."
        }]
    return [_validate_item(item, f"Observation {number}") for number, item in enumerate(items, 1)]


def _validate_item(item, label):
    if not isinstance(item, dict):
        raise ValueError(f"{label} must be a JSON object.")
    missing = [key for key in KEYS if key not in item]
    if missing:
        raise ValueError(f"{label} is missing: {', '.join(missing)}.")
    part, damage = item["part"], item["damage"]
    if not isinstance(part, str) or not normalize_part(part):
        raise ValueError(f"{label}: part must be a non-empty string.")
    if item["visible"] not in (0, 1) or isinstance(item["visible"], float):
        raise ValueError(f"{label}: visible must be true or false.")
    if damage not in DAMAGE_VALUES:
        raise ValueError(f"{label}: damage must be one of: {', '.join(DAMAGE_VALUES)}.")
    for key in ("damage_description", "visibility_limit"):
        if item[key] is not None and not isinstance(item[key], str):
            raise ValueError(f"{label}: {key} must be text or null.")

    description, limit = item["damage_description"], item["visibility_limit"]
    if not item["visible"]:
        if damage != "not_assessed":
            note = f'The model reported damage "{damage}" on a part it could not see.'
            limit = f"{limit} {note}" if limit else note
        damage, description = "not_assessed", None
    return {
        "part_raw": part.strip(),
        "part_normalized": normalize_part(part),
        "visible": int(item["visible"]),
        "damage": damage,
        "damage_description": description,
        "visibility_limit": limit
    }
