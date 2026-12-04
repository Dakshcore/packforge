"""Legal Metrology (Packaged Commodities) Rules 2011, India. Rule ids LM_*.

Port of packages/rules/src/legal-metrology.ts. Ported as-is (PORTING_NOTES.md,
prompt 4c): only the first text of each role is format-checked, the MRP check
only looks at the first three letters, and any ASCII digit satisfies the
net-quantity check.
"""

import re

from app.domain.rules._js import js_trim
from app.domain.rules.core import ComplianceInput, ComplianceText, Declaration, Finding, RulePackResult
from app.domain.shared.js import js_number_to_string, to_js_number


def lm_min_letter_height_mm(area_mm2: float) -> float:
    """Minimum letter height (mm) for the principal display panel's area.

    The thresholds are in cm². A NaN area fails every comparison and gets 4 mm,
    as in JavaScript. to_js_number: an integer too big for a double is infinite
    in JavaScript, where Python would raise OverflowError on the division.
    """
    cm2 = to_js_number(area_mm2) / 100
    if cm2 < 100:
        return 1.0
    if cm2 < 250:
        return 1.5
    if cm2 < 500:
        return 2.5
    if cm2 < 1000:
        return 3.0
    return 4.0


REQUIRED_ROLES = ("net-quantity", "mrp", "manufacturer", "consumer-care", "country-of-origin")

# /^MRP/i in JavaScript (no u flag). Its case-insensitive matching only pairs
# characters whose upper case is the same single character, so it accepts
# exactly these six letters. Python's re.IGNORECASE uses other folding rules;
# spelling the cases out avoids any doubt. re.match anchors at the start, like ^.
_MRP_PREFIX = re.compile(r"[Mm][Rr][Pp]")
# /\d/: an ASCII digit anywhere. Python's \d would also accept "१" or "٣".
_ANY_DIGIT = re.compile(r"[0-9]")


def _first_with_role(texts: list[ComplianceText], role: str) -> ComplianceText | None:
    """texts.find(t => t.role === role): the first match only."""
    return next((t for t in texts if t.role == role), None)


def evaluate_legal_metrology(input: ComplianceInput) -> RulePackResult:
    findings: list[Finding] = []
    drafted: list[Declaration] = []
    for role in REQUIRED_ROLES:
        if _first_with_role(input.texts, role) is None:
            findings.append(
                {
                    "rule": "LM_REQUIRED_" + role.upper().replace("-", "_"),
                    "severity": "BLOCKER",
                    "message": "Missing mandatory declaration: " + role,
                }
            )
    for t in input.texts:
        floor = lm_min_letter_height_mm(t.panel_area_mm2)
        if to_js_number(t.font_size_mm) < floor:
            findings.append(
                {
                    "rule": "LM_MIN_LETTER_HEIGHT",
                    "severity": "BLOCKER",
                    "elementId": t.id,
                    # Numbers print the JavaScript way: 1.0 -> "1", 1e-7 -> "1e-7".
                    "message": "Font "
                    + js_number_to_string(t.font_size_mm)
                    + "mm below "
                    + js_number_to_string(floor)
                    + "mm minimum for panel area",
                }
            )
    mrp = _first_with_role(input.texts, "mrp")
    if mrp is not None and not _MRP_PREFIX.match(js_trim(mrp.text)):
        findings.append(
            {
                "rule": "LM_MRP_FORMAT",
                "severity": "WARN",
                "elementId": mrp.id,
                "message": "MRP line should start with MRP (incl. of all taxes)",
            }
        )
    nq = _first_with_role(input.texts, "net-quantity")
    if nq is not None and not _ANY_DIGIT.search(nq.text):
        findings.append(
            {
                "rule": "LM_NET_QTY_NUMERIC",
                "severity": "BLOCKER",
                "elementId": nq.id,
                "message": "Net quantity must state a numeric value with unit",
            }
        )
    drafted.append({"role": "country-of-origin", "text": "Country of Origin: India"})
    drafted.append({"role": "mrp", "text": "MRP Rs. ___ (incl. of all taxes)"})
    return {"findings": findings, "drafted": drafted}
