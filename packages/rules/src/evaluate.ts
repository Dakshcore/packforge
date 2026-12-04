// Aggregates rule domains into one ComplianceReport (spec 5.7 output shape).
import type { ComplianceInput, ComplianceReport, Declaration, Finding } from "./core.ts";
import { evaluateLegalMetrology } from "./legal-metrology.ts";
import { evaluateFssai, evaluateEpr, evaluateBarcodeRules } from "./india-food.ts";

export const RULESET_VERSION = "in-1.0.0";
export function evaluateCompliance(input: ComplianceInput): ComplianceReport {
  const parts = [evaluateLegalMetrology(input), evaluateFssai(input), evaluateEpr(input), evaluateBarcodeRules(input)];
  const findings: Finding[] = parts.flatMap(p => p.findings);
  const drafted: Declaration[] = parts.flatMap(p => p.drafted);
  return { jurisdiction: input.jurisdiction, category: input.category, rulesetVersion: RULESET_VERSION, findings, drafted };
}