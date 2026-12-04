"""Barcode maths and spec checks (packages/shared/src/barcode.ts). Rendering is elsewhere.

Ported as-is, oddities included (each is in PORTING_NOTES.md):
- `ean13_checksum` reads a space (or any other JavaScript whitespace) as the
  digit 0, because the TS code uses Number(" "), which is 0.
- `validate_barcode_spec` raises, instead of returning an error, for a UPC-A
  value that is not 12 digits.
"""

import re
from typing import Literal

from app.domain.shared.errors import DomainError
from app.domain.shared.js import js_math_round, utf16_units
from app.schema import ApiModel

BarcodeSymbology = Literal["EAN13", "UPCA", "GS128", "QR"]

EAN13_MAG_MIN = 0.8
EAN13_MAG_MAX = 2.0
QUIET_ZONE_MULT = 11  # x-module widths in total (about 3 left + 7 right at 1x)


class BarcodeSpec(ApiModel):
    # The TS type lists four symbologies, but the API accepts any string here
    # (zod `z.string()`); unknown ones are simply not checked.
    symbology: str
    value: str
    height_mm: float  # bar height (GS1: 13 mm nominal, 10 mm minimum at 100%)
    magnification: float  # 0.8 .. 2.0 for EAN/UPC


# Characters JavaScript's Number() reads as empty text, and so as 0.
_JS_WHITESPACE = frozenset(
    map(ord, "\t\n\v\f\r             "
             "     　﻿")
)  # fmt: skip


def _js_digit(units: list[int], index: int) -> int | None:
    """Number(text[index]) for one UTF-16 unit: its digit, 0 for whitespace, None for NaN."""
    if index >= len(units):
        return None  # text[index] is undefined, and Number(undefined) is NaN
    unit = units[index]
    if 0x30 <= unit <= 0x39:
        return unit - 0x30
    if unit in _JS_WHITESPACE:
        return 0
    return None


def ean13_checksum(digits12: str) -> int:
    """The EAN-13 check digit for the first 12 digits."""
    units = list(utf16_units(digits12))
    total = 0
    for i in range(12):
        digit = _js_digit(units, i)
        if digit is None:
            raise DomainError("EAN-13 needs 12 numeric digits before the check digit")
        total += digit * (1 if i % 2 == 0 else 3)
    return (10 - total % 10) % 10


def is_valid_ean13(code: str) -> bool:
    # fullmatch, not re.match with "$": Python's "$" also matches before a final
    # newline, JavaScript's does not.
    if not re.fullmatch(r"[0-9]{13}", code):
        return False
    return ean13_checksum(code[:12]) == int(code[12])


def upca_to_ean13(upca: str) -> str:
    if not re.fullmatch(r"[0-9]{12}", upca):
        raise DomainError("UPC-A must be 12 digits")
    return "0" + upca


def ean13_width_mm(magnification: float) -> float:
    """Symbol width in mm at this magnification, rounded to 0.01 mm."""
    return js_math_round(37.29 * magnification * 100) / 100


def validate_barcode_spec(spec: BarcodeSpec) -> list[str]:
    """Problems with the spec, as messages; empty when it is fine."""
    errors: list[str] = []
    if spec.symbology in ("EAN13", "UPCA"):
        if spec.magnification < EAN13_MAG_MIN or spec.magnification > EAN13_MAG_MAX:
            errors.append("magnification outside GS1 range 0.8-2.0")
        if spec.height_mm < 10:
            errors.append("bar height below 10mm GS1 minimum")
        raw = upca_to_ean13(spec.value) if spec.symbology == "UPCA" else spec.value
        if not is_valid_ean13(raw):
            errors.append("checksum invalid for " + spec.symbology)
    if spec.symbology == "QR" and spec.height_mm < 10:
        errors.append("QR below 10mm minimum scan size")
    return errors
