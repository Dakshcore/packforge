"""A small JSON-Schema-subset validator (packages/shared/src/schema/validator.ts; DECISIONS.md D4).

Supported keywords: type, required, properties, additionalProperties, enum,
minimum, maximum, minLength, maxLength, minItems, items.

`POST /projects` returns these issues in its 422 body, so paths, messages and
their order must match the TS output exactly. JavaScript details kept:
- string lengths count UTF-16 units (an emoji counts as 2);
- numbers in messages are printed the JavaScript way ("5", not "5.0");
- `enum` compares like Array.includes: 1 equals 1.0, but true is not 1;
- `key in object` also finds the names every JavaScript object inherits
  ("constructor", "toString", ...), so such keys are never reported as
  unexpected properties and always count as present (PORTING_NOTES.md).
"""

import math
from typing import Any, Literal, TypedDict

from app.domain.shared.js import js_keys, js_length, js_number_to_string


class ValidationIssue(TypedDict):
    path: str
    keyword: str
    message: str


class JsonSchemaNode(TypedDict, total=False):
    type: Literal["object", "array", "string", "number", "boolean"]
    required: list[str]
    properties: dict[str, "JsonSchemaNode"]
    additionalProperties: Literal[False]
    enum: list[str | int | float]
    minimum: int | float
    maximum: int | float
    minLength: int
    maxLength: int
    minItems: int
    items: "JsonSchemaNode"


# Properties every plain JavaScript object inherits from Object.prototype.
_OBJECT_PROTOTYPE_KEYS = frozenset(
    {
        "constructor", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString",
        "toString", "valueOf", "__proto__", "__defineGetter__", "__defineSetter__", "__lookupGetter__",
        "__lookupSetter__",
    }
)  # fmt: skip


def _js_in(key: str, obj: dict[str, Any]) -> bool:
    """JavaScript's `key in obj` for a plain object."""
    return key in obj or key in _OBJECT_PROTOTYPE_KEYS


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def js_type_of(value: Any) -> str:
    """The TS typeOf(): "null", "array", or JavaScript's typeof."""
    if value is None:
        return "null"
    if isinstance(value, list):
        return "array"
    if isinstance(value, bool):
        return "boolean"
    if _is_number(value):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    raise TypeError(f"not JSON data: {value!r}")


def _same_value_zero(a: Any, b: Any) -> bool:
    """How Array.includes compares: by value for numbers (NaN equals NaN), and types must match."""
    if _is_number(a) and _is_number(b):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    if a is None or b is None:
        return a is b
    return a is b  # objects and arrays: the very same object


def validate_against_schema(value: Any, schema: JsonSchemaNode, path: str = "$") -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if "type" in schema and js_type_of(value) != schema["type"]:
        issues.append(
            {
                "path": path,
                "keyword": "type",
                "message": f"{path}: expected {schema['type']}, got {js_type_of(value)}",
            }
        )
        return issues
    if "enum" in schema and not any(_same_value_zero(option, value) for option in schema["enum"]):
        issues.append({"path": path, "keyword": "enum", "message": path + ": value not in enum"})
    if _is_number(value):
        if "minimum" in schema and value < schema["minimum"]:
            message = (
                f"{path}: {js_number_to_string(value)} < minimum {js_number_to_string(schema['minimum'])}"
            )
            issues.append({"path": path, "keyword": "minimum", "message": message})
        if "maximum" in schema and value > schema["maximum"]:
            message = (
                f"{path}: {js_number_to_string(value)} > maximum {js_number_to_string(schema['maximum'])}"
            )
            issues.append({"path": path, "keyword": "maximum", "message": message})
    if isinstance(value, str):
        _check_string_bounds(value, schema, path, issues)
    if schema.get("type") == "object" and isinstance(value, dict):
        for key in schema.get("required", []):
            if not _js_in(key, value):
                issues.append(
                    {
                        "path": path,
                        "keyword": "required",
                        "message": f"{path}: missing required property {key}",
                    }
                )
        properties = schema.get("properties")
        if properties:
            for key, sub_schema in properties.items():
                # The schemas here never name inherited properties, so an own key is enough.
                if key in value:
                    issues.extend(validate_against_schema(value[key], sub_schema, path + "." + key))
        # `if (schema.properties)`: JavaScript treats {} as present, so an empty dict counts here.
        if schema.get("additionalProperties") is False and properties is not None:
            for key in js_keys(value):
                if not _js_in(key, properties):
                    message = f"{path}: unexpected property {key}"
                    issues.append({"path": path, "keyword": "additionalProperties", "message": message})
    if schema.get("type") == "array" and isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            message = f"{path}: fewer than {schema['minItems']} items"
            issues.append({"path": path, "keyword": "minItems", "message": message})
        if "items" in schema:
            for index, item in enumerate(value):
                issues.extend(validate_against_schema(item, schema["items"], f"{path}[{index}]"))
    return issues


def _check_string_bounds(
    value: str, schema: JsonSchemaNode, path: str, issues: list[ValidationIssue]
) -> None:
    length = js_length(value)
    if "minLength" in schema and length < schema["minLength"]:
        issues.append({"path": path, "keyword": "minLength", "message": path + ": bound violated"})
    if "maxLength" in schema and length > schema["maxLength"]:
        issues.append({"path": path, "keyword": "maxLength", "message": path + ": bound violated"})
