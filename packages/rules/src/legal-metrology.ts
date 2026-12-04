// Legal Metrology (Packaged Commodities) Rules 2011 - India. Rule ids LM-*.
import type { ComplianceInput, Declaration, Finding } from "./core.ts";

// Minimum letter height (mm) by principal display panel area (cm2).
export function lmMinLetterHeightMm(areaMm2: number): number {
  const cm2 = areaMm2 / 100;
  if (cm2 < 100) return 1.0;
  if (cm2 < 250) return 1.5;
  if (cm2 < 500) return 2.5;
  if (cm2 < 1000) return 3.0;
  return 4.0;
}
const REQUIRED_ROLES = ["net-quantity", "mrp", "manufacturer", "consumer-care", "country-of-origin"] as const;
export function evaluateLegalMetrology(input: ComplianceInput): { findings: Finding[]; drafted: Declaration[] } {
  const findings: Finding[] = [];
  const drafted: Declaration[] = [];
  for (const role of REQUIRED_ROLES) {
    const hit = input.texts.find(t => t.role === role);
    if (!hit) {
      findings.push({ rule: "LM_REQUIRED_" + role.toUpperCase().replace(/-/g, "_"), severity: "BLOCKER", message: "Missing mandatory declaration: " + role });
    }
  }
  for (const t of input.texts) {
    const floor = lmMinLetterHeightMm(t.panelAreaMm2);
    if (t.fontSizeMm < floor) {
      findings.push({ rule: "LM_MIN_LETTER_HEIGHT", severity: "BLOCKER", elementId: t.id, message: "Font " + t.fontSizeMm + "mm below " + floor + "mm minimum for panel area" });
    }
  }
  const mrp = input.texts.find(t => t.role === "mrp");
  if (mrp && !/^MRP/i.test(mrp.text.trim())) {
    findings.push({ rule: "LM_MRP_FORMAT", severity: "WARN", elementId: mrp.id, message: "MRP line should start with MRP (incl. of all taxes)" });
  }
  const nq = input.texts.find(t => t.role === "net-quantity");
  if (nq && !/\d/.test(nq.text)) {
    findings.push({ rule: "LM_NET_QTY_NUMERIC", severity: "BLOCKER", elementId: nq.id, message: "Net quantity must state a numeric value with unit" });
  }
  drafted.push({ role: "country-of-origin", text: "Country of Origin: India" });
  drafted.push({ role: "mrp", text: "MRP Rs. ___ (incl. of all taxes)" });
  return { findings, drafted };
}