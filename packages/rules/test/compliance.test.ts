import { test } from "node:test";
import assert from "node:assert/strict";
import { evaluateCompliance, approveCompliance, lmMinLetterHeightMm } from "../src/index.ts";
import type { ComplianceInput } from "../src/index.ts";

const BASE: ComplianceInput = {
  jurisdiction: "IN", category: "food", channel: "retail_shelf",
  texts: [
    { id: "t1", role: "net-quantity", text: "Net Qty: 100 g", fontSizeMm: 2, panelAreaMm2: 13500 },
    { id: "t2", role: "mrp", text: "MRP Rs. 299 incl. of all taxes", fontSizeMm: 2, panelAreaMm2: 13500 },
    { id: "t3", role: "manufacturer", text: "Mfd by ACME Foods", fontSizeMm: 2, panelAreaMm2: 13500 },
    { id: "t4", role: "consumer-care", text: "care@acme.in", fontSizeMm: 2, panelAreaMm2: 13500 },
    { id: "t5", role: "country-of-origin", text: "Country of Origin: India", fontSizeMm: 2, panelAreaMm2: 13500 },
    { id: "t6", role: "fssai-license", text: "FSSAI Lic. No. 10012345678901", fontSizeMm: 2, panelAreaMm2: 13500 },
    { id: "t7", role: "veg-mark", text: "[Veg]", fontSizeMm: 2, panelAreaMm2: 13500 },
    { id: "t8", role: "ingredients", text: "Ingredients: ...", fontSizeMm: 2, panelAreaMm2: 13500 },
  ],
  barcode: { symbology: "EAN13", value: "8901234567890", heightMm: 12, magnification: 1 },
  substrate: "SBS", hasNutritionPanel: true,
};
test("fully compliant food pack: zero blockers, declarations drafted", () => {
  const r = evaluateCompliance(BASE);
  const blockers = r.findings.filter(f => f.severity === "BLOCKER");
  assert.deepEqual(blockers, []);
  assert.ok(r.drafted.some(d => d.role === "country-of-origin"));
  const approved = approveCompliance(r, "user-1", "2026-12-03T00:00:00Z");
  assert.equal(approved.approvedByUserId, "user-1");
});

test("approval gate: blocked by BLOCKERs, immutable once set", () => {
  const broken = evaluateCompliance({ ...BASE, texts: BASE.texts.filter(t => t.role !== "mrp") });
  assert.ok(broken.findings.some(f => f.rule === "LM_REQUIRED_MRP" && f.severity === "BLOCKER"));
  assert.throws(() => approveCompliance(broken, "u", "t"));
  const ok = evaluateCompliance(BASE);
  const once = approveCompliance(ok, "u", "t1");
  assert.throws(() => approveCompliance(once, "u", "t2"));
});
test("tiny font trips LM letter-height blocker", () => {
  const tiny = evaluateCompliance({ ...BASE, texts: BASE.texts.map(t => ({ ...t, fontSizeMm: 0.8 })) });
  assert.ok(tiny.findings.some(f => f.rule === "LM_MIN_LETTER_HEIGHT"));
});
test("bad barcode and metallized substrate flagged", () => {
  const bad = evaluateCompliance({ ...BASE, barcode: { symbology: "EAN13", value: "8901234567891", heightMm: 8, magnification: 0.5 } });
  assert.ok(bad.findings.some(f => f.rule === "GS1_SPEC"));
  const ml = evaluateCompliance({ ...BASE, substrate: "MET_PET" });
  assert.ok(ml.findings.some(f => f.rule === "EPR_MLAYER"));
  assert.ok(lmMinLetterHeightMm(20000) > lmMinLetterHeightMm(5000));
});