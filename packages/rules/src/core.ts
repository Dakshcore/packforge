// Compliance rule-pack core (spec 5.7). Rules are versioned DATA evaluated
// deterministically; the engine drafts declarations, humans approve (Law #6).

export type Severity = "BLOCKER" | "WARN" | "INFO";

export interface Finding {
  rule: string;
  severity: Severity;
  message: string;
  elementId?: string;
}
export interface Declaration {
  role: string;
  text: string;
}
export interface ComplianceInput {
  jurisdiction: string;
  category: string;
  channel: string;
  netQuantityG?: number;
  fillVolumeMl?: number;
  texts: Array<{ id: string; role: string; text: string; fontSizeMm: number; panelAreaMm2: number }>;
  barcode?: { symbology: string; value: string; heightMm: number; magnification: number };
  substrate: string;
  hasNutritionPanel?: boolean;
}
export interface ComplianceReport {
  jurisdiction: string;
  category: string;
  rulesetVersion: string;
  findings: Finding[];
  drafted: Declaration[];
  approvedByUserId?: string;
  approvedAt?: string;
}
// Human sign-off gate (Law #6): immutable once set; blocked by unresolved BLOCKERs.
export function approveCompliance(r: ComplianceReport, userId: string, atIso: string): ComplianceReport {
  if (r.approvedAt) throw new Error("compliance report already approved (immutable)");
  const blockers = r.findings.filter(f => f.severity === "BLOCKER");
  if (blockers.length > 0) throw new Error("cannot approve: " + blockers.length + " BLOCKER finding(s) unresolved");
  return { ...r, approvedByUserId: userId, approvedAt: atIso };
}