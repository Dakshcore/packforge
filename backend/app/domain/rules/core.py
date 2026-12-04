"""Compliance rule-pack core (packages/rules/src/core.ts, spec 5.7).

Rules are versioned data evaluated deterministically; the engine drafts
declarations and a human approves them ("Law #6").

Two kinds of shapes, on purpose:
- The input (`ComplianceInput`) is a Pydantic model. The rules only read it, so
  field order does not matter, and the route can build it from the request body
  and the design document with type checking.
- The outputs (findings, declarations, the report) are plain dicts whose keys
  are in the order the TS code writes them, because that order shows in the
  JSON response. The approval route also reads a report back from Postgres,
  which reorders the keys, and the TS code keeps that order in its answer; a
  Pydantic model would put its own order back. The TypedDicts below only
  describe the dicts for type checkers. Their keys are camelCase because they
  are the JSON names.
"""

from typing import Any, Literal, NotRequired, TypedDict

from pydantic import StrictBool

from app.domain.shared import BarcodeSpec, DomainError, JsNumber
from app.domain.shared.js import js_number_to_string, js_truthy
from app.schema import ApiModel

Severity = Literal["BLOCKER", "WARN", "INFO"]


class Finding(TypedDict):
    # Key order as the TS literals write it: elementId, when present, comes
    # before message (the TS interface lists it last, but that does not matter).
    rule: str
    severity: Severity
    elementId: NotRequired[str]
    message: str


class Declaration(TypedDict):
    role: str
    text: str


class RulePackResult(TypedDict):
    """What each rule domain (legal metrology, FSSAI, EPR, GS1) returns."""

    findings: list[Finding]
    drafted: list[Declaration]


class ComplianceReport(TypedDict):
    jurisdiction: str
    category: str
    rulesetVersion: str
    findings: list[Finding]
    drafted: list[Declaration]
    approvedByUserId: NotRequired[str]
    approvedAt: NotRequired[str]


class ComplianceText(ApiModel):
    """One text element of the design, with the area of the panel it sits on."""

    id: str
    role: str
    text: str
    font_size_mm: JsNumber
    panel_area_mm2: JsNumber


class ComplianceInput(ApiModel):
    jurisdiction: str
    category: str
    channel: str
    # Accepted but not read by any rule (the TS code does the same).
    net_quantity_g: JsNumber | None = None
    fill_volume_ml: JsNumber | None = None
    texts: list[ComplianceText]
    barcode: BarcodeSpec | None = None
    substrate: str
    has_nutrition_panel: StrictBool | None = None


def approve_compliance(
    report: ComplianceReport | dict[str, Any], user_id: str, at_iso: str
) -> ComplianceReport:
    """The human sign-off gate (Law #6): immutable once set, refused while BLOCKERs stand.

    Takes the report as a plain dict (as read back from the database) and
    returns a new dict with the same keys in the same order, plus
    approvedByUserId and approvedAt. A key the report already had keeps its
    position and gets the new value, exactly as JavaScript's
    `{ ...r, approvedByUserId, approvedAt }` does.
    """
    # `if (r.approvedAt)`: "", 0, null and false do not count as approved.
    if js_truthy(report.get("approvedAt")):
        raise DomainError("compliance report already approved (immutable)")
    blockers = [f for f in report["findings"] if f.get("severity") == "BLOCKER"]
    if len(blockers) > 0:
        raise DomainError(
            "cannot approve: " + js_number_to_string(len(blockers)) + " BLOCKER finding(s) unresolved"
        )
    approved: dict[str, Any] = {**report, "approvedByUserId": user_id, "approvedAt": at_iso}
    return approved  # type: ignore[return-value]
