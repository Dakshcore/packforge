"""Barcode maths (the EAN test in packages/shared/test/design.test.ts, plus fixtures from the TS code)."""

from collections.abc import Callable
from typing import Any

import pytest

from app.domain.shared import (
    BarcodeSpec,
    DomainError,
    ean13_checksum,
    ean13_width_mm,
    is_valid_ean13,
    upca_to_ean13,
    validate_barcode_spec,
)
from app.domain.shared.js import js_number_to_string
from tests.helpers import load_fixture

FIXTURE = load_fixture("shared_barcode.json")


def outcome(fn: Callable[[], Any]) -> dict[str, Any]:
    """{"result": ...} or {"throws": message}, like the fixture script records."""
    try:
        return {"result": fn()}
    except DomainError as error:
        return {"throws": str(error)}


# --- ported from design.test.ts ---


def test_ean13_checksum_maths() -> None:
    assert ean13_checksum("890123456789") == 0
    assert is_valid_ean13("8901234567890")
    assert not is_valid_ean13("8901234567891")
    good = BarcodeSpec(symbology="EAN13", value="8901234567890", height_mm=12, magnification=1)
    assert validate_barcode_spec(good) == []
    bad = BarcodeSpec(symbology="EAN13", value="8901234567891", height_mm=8, magnification=0.5)
    assert len(validate_barcode_spec(bad)) >= 3
    assert 37 < ean13_width_mm(1) < 38


# --- against the TS output ---


@pytest.mark.parametrize("case", FIXTURE["ean13Checksum"], ids=lambda case: repr(case["input"]))
def test_checksum_matches_typescript(case: dict) -> None:
    expected = {k: v for k, v in case.items() if k != "input"}
    assert outcome(lambda: ean13_checksum(case["input"])) == expected


@pytest.mark.parametrize("case", FIXTURE["isValidEan13"], ids=lambda case: repr(case["input"]))
def test_is_valid_matches_typescript(case: dict) -> None:
    assert outcome(lambda: is_valid_ean13(case["input"])) == {"result": case["result"]}


@pytest.mark.parametrize("case", FIXTURE["upcaToEan13"], ids=lambda case: repr(case["input"]))
def test_upca_matches_typescript(case: dict) -> None:
    expected = {k: v for k, v in case.items() if k != "input"}
    assert outcome(lambda: upca_to_ean13(case["input"])) == expected


@pytest.mark.parametrize("case", FIXTURE["ean13WidthMm"], ids=lambda case: repr(case["input"]))
def test_width_matches_typescript(case: dict) -> None:
    assert js_number_to_string(ean13_width_mm(case["input"])) == case["result"]


@pytest.mark.parametrize("case", FIXTURE["validateBarcodeSpec"], ids=lambda case: repr(case["spec"]))
def test_spec_validation_matches_typescript(case: dict) -> None:
    spec = BarcodeSpec.model_validate(case["spec"])
    expected = {k: v for k, v in case.items() if k != "spec"}
    assert outcome(lambda: validate_barcode_spec(spec)) == expected


def test_space_counts_as_zero_like_javascript() -> None:
    """Oddity kept from the TS code: Number(" ") is 0, so a space passes as the digit 0."""
    assert ean13_checksum("89012345678 ") == ean13_checksum("890123456780")
