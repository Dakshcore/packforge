"""FSSAI (Labelling & Display) Regulations 2020, EPR (Plastic Waste Management Rules) and GS1 checks.

Port of packages/rules/src/india-food.ts. Two known bugs are kept on purpose
(PORTING_NOTES.md, "Known domain bugs" and prompt 4c):
- the EPR classifier matches substrings, so "paper" counts as plastic ("pe");
- a missing nutrition panel or allergen declaration is only a WARN, so it does
  not block approval.
"""

import re

from app.domain.rules.core import ComplianceInput, Declaration, Finding, RulePackResult
from app.domain.shared import validate_barcode_spec

FOOD_CATS = ("food", "beverage", "supplement")

# /\d{14}/: 14 ASCII digits in a row, anywhere. Python's \d would also accept
# Devanagari or fullwidth digits, which JavaScript's \d does not.
_FSSAI_LICENSE = re.compile(r"[0-9]{14}")

# The three EPR patterns, copied unchanged. They contain only ASCII letters,
# "_", "-" and [^a-z], have no flags and no "$", so Python's re.search accepts
# exactly the strings JavaScript's .test() accepts (none of them is a /g regex,
# so .test() keeps no state between calls).
_EPR_MULTILAYER = re.compile(r"metalli[sz]ed|(^|[^a-z])met[_-]|laminate|multilayer")
_EPR_FLEXIBLE = re.compile(r"pe|pp|pet|plastic|film|pouch")  # bug kept: "paper" contains "pe"
_EPR_RIGID = re.compile(r"rigid|bottle|jar")


def evaluate_fssai(input: ComplianceInput) -> RulePackResult:
    findings: list[Finding] = []
    drafted: list[Declaration] = []
    if input.category not in FOOD_CATS:
        return {"findings": findings, "drafted": drafted}
    lic = next((t for t in input.texts if t.role == "fssai-license"), None)
    if lic is None:
        findings.append(
            {
                "rule": "FSSAI_LICENSE_MISSING",
                "severity": "BLOCKER",
                "message": "FSSAI license number required on food packs",
            }
        )
    elif not _FSSAI_LICENSE.search(lic.text):
        findings.append(
            {
                "rule": "FSSAI_LICENSE_FORMAT",
                "severity": "BLOCKER",
                "elementId": lic.id,
                "message": "License number must be 14 digits",
            }
        )
    mark = next((t for t in input.texts if t.role in ("veg-mark", "nonveg-mark")), None)
    if mark is None:
        findings.append(
            {"rule": "FSSAI_VEG_MARK", "severity": "BLOCKER", "message": "Veg/non-veg symbol required"}
        )
    if not any(t.role == "ingredients" for t in input.texts):
        findings.append(
            {
                "rule": "FSSAI_INGREDIENTS",
                "severity": "BLOCKER",
                "message": "Ingredient list required (descending order by weight)",
            }
        )
    if not any(t.role == "allergens" for t in input.texts):
        # Known bug kept: the regulation makes this mandatory, but it is only a WARN.
        findings.append(
            {
                "rule": "FSSAI_ALLERGENS",
                "severity": "WARN",
                "message": "Allergen declaration recommended (contain/gluten-free statement)",
            }
        )
    if not input.has_nutrition_panel:  # absent (None) counts as "no panel", like undefined
        # Known bug kept: the message says "required", but the severity is WARN.
        findings.append(
            {
                "rule": "FSSAI_NUTRITION",
                "severity": "WARN",
                "message": "Nutrition information panel required per 100g/serving",
            }
        )
    if input.channel in ("ecomm_courier", "quick_commerce"):
        drafted.append(
            {"role": "ecomm-display", "text": "Display veg mark + FSSAI + MRP on e-commerce listing images"}
        )
    return {"findings": findings, "drafted": drafted}


def evaluate_epr(input: ComplianceInput) -> RulePackResult:
    findings: list[Finding] = []
    drafted: list[Declaration] = []
    # Python's lower() and JavaScript's toLowerCase() agree on every character
    # that can produce a-z, "_" or "-" (checked for all code points against
    # Node in tests/test_rules.py), which is all the patterns can see.
    s = input.substrate.lower()
    cat = "paper (EPR not applicable as plastic)"
    if _EPR_MULTILAYER.search(s):
        cat = "Category III - Multilayer plastic"
    elif _EPR_FLEXIBLE.search(s):
        cat = "Category II - Flexible plastic"
    elif _EPR_RIGID.search(s):
        cat = "Category I - Rigid plastic"
    drafted.append({"role": "recycling", "text": "EPR: " + cat})
    if cat.startswith("Category III"):
        findings.append(
            {
                "rule": "EPR_MLAYER",
                "severity": "WARN",
                "message": "Multilayer plastic carries highest EPR fees; consider mono-material alternative",
            }
        )
        drafted.append({"role": "recycling-alt", "text": "Alternative: mono-PE or paper barrier laminate"})
    return {"findings": findings, "drafted": drafted}


def evaluate_barcode_rules(input: ComplianceInput) -> RulePackResult:
    """GS1 checks on the barcode spec.

    validate_barcode_spec raises DomainError("UPC-A must be 12 digits") for a
    UPC-A value that is not 12 digits instead of reporting it. That is not
    caught here (nor in the TS code), so evaluate_compliance raises it and the
    API answers 422 with that message (PORTING_NOTES.md, prompt 4c).
    """
    findings: list[Finding] = []
    if input.barcode is None:
        findings.append(
            {
                "rule": "GS1_MISSING",
                "severity": "WARN",
                "message": "No barcode on pack; retail channels require GTIN",
            }
        )
        return {"findings": findings, "drafted": []}
    for e in validate_barcode_spec(input.barcode):
        findings.append({"rule": "GS1_SPEC", "severity": "BLOCKER", "message": "Barcode: " + e})
    return {"findings": findings, "drafted": []}
