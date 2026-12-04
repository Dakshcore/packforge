"""Runs every rule domain and builds one ComplianceReport (packages/rules/src/evaluate.ts, spec 5.7)."""

from app.domain.rules.core import ComplianceInput, ComplianceReport, Declaration, Finding
from app.domain.rules.india_food import evaluate_barcode_rules, evaluate_epr, evaluate_fssai
from app.domain.rules.legal_metrology import evaluate_legal_metrology

RULESET_VERSION = "in-1.0.0"


def evaluate_compliance(input: ComplianceInput) -> ComplianceReport:
    """Findings and drafted declarations, in rule-domain order: legal metrology, FSSAI, EPR, GS1.

    Only Indian rules exist: `jurisdiction` is copied into the report but does
    not choose the rules. Raises DomainError("UPC-A must be 12 digits") for a
    bad UPC-A barcode value (see evaluate_barcode_rules).
    """
    parts = [
        evaluate_legal_metrology(input),
        evaluate_fssai(input),
        evaluate_epr(input),
        evaluate_barcode_rules(input),
    ]
    findings: list[Finding] = [f for p in parts for f in p["findings"]]
    drafted: list[Declaration] = [d for p in parts for d in p["drafted"]]
    return {
        "jurisdiction": input.jurisdiction,
        "category": input.category,
        "rulesetVersion": RULESET_VERSION,
        "findings": findings,
        "drafted": drafted,
    }
