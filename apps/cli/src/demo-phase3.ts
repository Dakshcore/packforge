// Phase 3 acceptance demo: compliance -> cost -> preflight -> die exports.
import { writeFileSync, mkdirSync } from "node:fs";
import { instantiate, toCf2, toDxf } from "@packforge/dielines";
import { evaluateCompliance, approveCompliance } from "@packforge/rules";
import { estimateCost, sustainabilityScore } from "@packforge/cost";
import { runPreflight } from "@packforge/preflight";
import { createDesignDocument } from "@packforge/shared";
mkdirSync("out", { recursive: true });
const params = { L: 90, W: 40, H: 150 };
const doc = createDesignDocument("demo", "proj", "STE", params, "SBS", 350);
doc.panels = [{ panelId: "back", graphics: [{ id: "bc1", kind: "barcode", svg: "", source: "engine", digits: "8901234567890" }], texts: [
  { id: "t1", role: "net-quantity", text: "Net Qty: 100 g", x: 10, y: 10, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" },
  { id: "t2", role: "mrp", text: "MRP Rs. 299 incl. of all taxes", x: 10, y: 20, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" },
  { id: "t3", role: "manufacturer", text: "Mfd by ACME", x: 10, y: 30, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" },
  { id: "t4", role: "consumer-care", text: "care@acme.in", x: 10, y: 40, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" },
  { id: "t5", role: "country-of-origin", text: "Origin: India", x: 10, y: 50, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" },
  { id: "t6", role: "fssai-license", text: "FSSAI Lic. No. 10012345678901", x: 10, y: 60, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" },
  { id: "t7", role: "veg-mark", text: "[Veg]", x: 10, y: 70, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" },
  { id: "t8", role: "ingredients", text: "Ingredients: ...", x: 10, y: 80, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" }], finishes: [{ id: "f1", kind: "foil", path: "M0 0 L10 10" }] }];
const report = evaluateCompliance({ jurisdiction: "IN", category: "food", channel: "retail_shelf", texts: doc.panels[0]!.texts.map(t => ({ id: t.id, role: t.role, text: t.text, fontSizeMm: t.fontSizeMm, panelAreaMm2: 13500 })), barcode: { symbology: "EAN13", value: "8901234567890", heightMm: 12, magnification: 1 }, substrate: "SBS", hasNutritionPanel: true });
console.log("== Compliance ==");
for (const f of report.findings) console.log(" ", f.severity, f.rule, "-", f.message);
const approved = approveCompliance(report, "demo-user", new Date().toISOString());
console.log("  approved by", approved.approvedByUserId, "at", approved.approvedAt);
console.log("== Cost (STE 90x40x150, SBS 350gsm, 4col + foil) ==");
for (const t of estimateCost({ templateCode: "STE", params, substrate: "SBS", gsm: 350, colors: 4, finishes: ["foil"], qtyTiers: [100, 500, 1000, 5000, 25000], targetUnitCostInr: 18 })) {
  console.log("  qty", String(t.qty).padStart(6), "Rs.", t.unitPriceInr.toFixed(2), t.overTarget ? "(over target)" : "");
}
console.log("  sustainability:", sustainabilityScore("SBS", 4).score, "/100");
const pf = runPreflight(doc);
console.log("== Preflight ==", pf.overallPass ? "PASS" : "FAIL");
for (const c of pf.checks) console.log(" ", c.state.padEnd(7), c.rule, "-", c.detail);
const g = instantiate("STE", params).graph;
writeFileSync("out/ste-demo.cf2", toCf2(g, "demo-order"));
writeFileSync("out/ste-demo.dxf", toDxf(g));
console.log("Die files: out/ste-demo.cf2 + out/ste-demo.dxf");
console.log("NOTE: PDF/X-4 requires Ghostscript in services/prepress - not faked here (Law #5).");