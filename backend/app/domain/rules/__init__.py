"""Port of packages/rules: Legal Metrology, FSSAI, EPR and GS1 rule packs, and the approval gate.

Mirrors packages/rules/src/index.ts, which re-exports every module, so
`from app.domain.rules import evaluate_compliance` works.

How the API uses it (apps/api/src/production.controller.ts):
- POST /designs/:id/compliance runs `evaluate_compliance` inside `invalid()`,
  so a DomainError becomes 422 with the same message. The report is a plain
  dict in the TS key order; store and return it as it is.
- POST /compliance/:reportId/approve runs `approve_compliance` on the stored
  report inside `transition()`, so a DomainError becomes 409.
"""

from app.domain.rules.core import (
    ComplianceInput,
    ComplianceReport,
    ComplianceText,
    Declaration,
    Finding,
    RulePackResult,
    Severity,
    approve_compliance,
)
from app.domain.rules.evaluate import RULESET_VERSION, evaluate_compliance
from app.domain.rules.india_food import FOOD_CATS, evaluate_barcode_rules, evaluate_epr, evaluate_fssai
from app.domain.rules.legal_metrology import REQUIRED_ROLES, evaluate_legal_metrology, lm_min_letter_height_mm

__all__ = [
    "FOOD_CATS",
    "REQUIRED_ROLES",
    "RULESET_VERSION",
    "ComplianceInput",
    "ComplianceReport",
    "ComplianceText",
    "Declaration",
    "Finding",
    "RulePackResult",
    "Severity",
    "approve_compliance",
    "evaluate_barcode_rules",
    "evaluate_compliance",
    "evaluate_epr",
    "evaluate_fssai",
    "evaluate_legal_metrology",
    "lm_min_letter_height_mm",
]
