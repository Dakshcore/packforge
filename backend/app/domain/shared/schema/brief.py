"""The brief schema (packages/shared/src/schema/brief.ts, spec 5.1).

LLM output must pass this before entering the pipeline: structured JSON only.
The API uses BRIEF_SCHEMA in `POST /projects`. `validate_brief` and
`detect_brief_conflicts` are used by the web app only; they are ported so the
whole package exists in Python.

Briefs are plain dicts here (what json.loads gives), as in the TS code, which
validates the raw request value.
"""

from typing import Any

from app.domain.shared.js import js_math_round, js_number_to_string, js_truthy
from app.domain.shared.schema.validator import JsonSchemaNode, ValidationIssue, validate_against_schema
from app.domain.shared.types import PRODUCT_CATEGORIES, SALES_CHANNELS, STORAGE_CONDITIONS

# Key order matters: issues are reported in this order.
BRIEF_SCHEMA: JsonSchemaNode = {
    "type": "object",
    "required": [
        "productName",
        "category",
        "fragile",
        "storage",
        "channel",
        "quantityTiers",
        "style",
        "clarifications",
    ],
    "additionalProperties": False,
    "properties": {
        "productName": {"type": "string", "minLength": 1, "maxLength": 120},
        "category": {"type": "string", "enum": list(PRODUCT_CATEGORIES)},
        "dimensions": {
            "type": "object",
            "required": ["lMm", "wMm", "hMm"],
            "additionalProperties": False,
            "properties": {
                "lMm": {"type": "number", "minimum": 5, "maximum": 3000},
                "wMm": {"type": "number", "minimum": 5, "maximum": 3000},
                "hMm": {"type": "number", "minimum": 5, "maximum": 3000},
            },
        },
        "fillVolumeMl": {"type": "number", "minimum": 1, "maximum": 50000},
        "weightG": {"type": "number", "minimum": 0, "maximum": 100000},
        "fragile": {"type": "boolean"},
        "storage": {"type": "string", "enum": list(STORAGE_CONDITIONS)},
        "channel": {"type": "string", "enum": list(SALES_CHANNELS)},
        "targetUnitCostInr": {"type": "number", "minimum": 1},
        "quantityTiers": {"type": "array", "minItems": 1, "items": {"type": "number", "minimum": 1}},
        "launchDate": {"type": "string"},
        "style": {
            "type": "object",
            "required": ["minimalism", "moodChips", "styleTransferOnly"],
            "additionalProperties": False,
            "properties": {
                "minimalism": {"type": "number", "minimum": 0, "maximum": 100},
                "moodChips": {"type": "array", "items": {"type": "string"}},
                "referenceImageAssetId": {"type": "string"},
                "styleTransferOnly": {"type": "boolean"},
            },
        },
        "brandKitId": {"type": "string"},
        "freeText": {"type": "string", "maxLength": 4000},
        "clarifications": {"type": "array", "items": {"type": "object"}},
    },
}


def validate_brief(data: Any) -> dict[str, Any]:
    """{"ok": True, "value": data} or {"ok": False, "errors": [issues]} (the TS result object)."""
    issues: list[ValidationIssue] = validate_against_schema(data, BRIEF_SCHEMA)
    return {"ok": True, "value": data} if not issues else {"ok": False, "errors": issues}


def detect_brief_conflicts(brief: dict[str, Any]) -> list[str]:
    """Up to three questions for the LLM clarifier, from simple checks. Expects a valid brief."""
    out: list[str] = []
    dimensions = brief.get("dimensions")
    # `brief.fillVolumeMl !== undefined`: a null value counts as present.
    if js_truthy(dimensions) and "fillVolumeMl" in brief:
        box_volume_ml = (dimensions["lMm"] * dimensions["wMm"] * dimensions["hMm"]) / 1000
        fill = brief["fillVolumeMl"]
        if (fill if fill is not None else 0) > box_volume_ml * 0.9:
            out.append(
                "Fill volume " + _js_text(fill) + " ml exceeds ~90% of box inner volume "
                + js_number_to_string(js_math_round(box_volume_ml))
                + " ml - confirm dimensions or fill volume."
            )  # fmt: skip
    cost = brief.get("targetUnitCostInr")
    if brief.get("channel") == "retail_shelf" and "targetUnitCostInr" in brief and (cost or 0) < 3:
        out.append(
            "Target unit cost below Rs.3 is unusual for retail-shelf packaging - confirm cost target"
            " or consider flexible formats."
        )
    if (
        brief["style"]["minimalism"] > 70
        and brief.get("category") == "cosmetic"
        and brief.get("channel") == "retail_shelf"
    ):
        out.append(
            "Minimalist cosmetic retail packs often need a foil/tactile accent to avoid shelf washout"
            " - keep maximalist accents?"
        )
    return out[:3]


def _js_text(value: Any) -> str:
    """What "text" + value gives in JavaScript, for the values a brief can hold here."""
    return "null" if value is None else js_number_to_string(value)
