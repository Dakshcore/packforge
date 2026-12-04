import { test } from "node:test";
import assert from "node:assert/strict";
import { runPreflight } from "../src/index.ts";
import { createDesignDocument, type DesignDocument } from "@packforge/shared";

function docWith(panelTexts: Array<{ x: number; y: number; fontSizeMm: number; digits?: string }>): DesignDocument {
  const doc = createDesignDocument("pf1", "proj", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350);
  doc.panels = [{ panelId: "front", graphics: panelTexts.filter(t => t.digits).map((t, i) => ({ id: "bc" + i, kind: "barcode" as const, svg: "", source: "engine" as const, digits: t.digits as string })), texts: panelTexts.map((t, i) => ({ id: "tx" + i, role: "marketing" as const, text: "Hi", x: t.x, y: t.y, fontSizeMm: t.fontSizeMm, fontFamily: "Inter", anchor: "start" as const, color: "#000" })), finishes: [] }];
  return doc;
}
test("clean doc passes with honest NOT_RUN entries", () => {
  const r = runPreflight(docWith([{ x: 10, y: 10, fontSizeMm: 2 }]));
  assert.ok(r.overallPass);
  assert.ok(r.checks.some(c => c.state === "NOT_RUN" && c.rule === "IMAGE_DPI"));
  assert.ok(r.checks.some(c => c.state === "NOT_RUN" && c.rule === "TOTAL_INK_COVERAGE"));
});
test("NEGATIVE: text outside safe zone fails overall", () => {
  const r = runPreflight(docWith([{ x: 2, y: 10, fontSizeMm: 2 }]));
  assert.ok(!r.overallPass);
  assert.ok(r.checks.some(c => c.rule === "SAFE_ZONE" && c.state === "FAIL"));
});
test("NEGATIVE: sub-1mm font fails MIN_FONT", () => {
  const r = runPreflight(docWith([{ x: 10, y: 10, fontSizeMm: 0.7 }]));
  assert.ok(!r.overallPass);
  assert.ok(r.checks.some(c => c.rule === "MIN_FONT" && c.state === "FAIL"));
});
test("NEGATIVE: bad barcode checksum fails", () => {
  const r = runPreflight(docWith([{ x: 10, y: 10, fontSizeMm: 2, digits: "8901234567891" }]));
  assert.ok(!r.overallPass);
  assert.ok(r.checks.some(c => c.rule === "BARCODE_CHECKSUM" && c.state === "FAIL"));
});
test("good barcode passes checksum", () => {
  const r = runPreflight(docWith([{ x: 10, y: 10, fontSizeMm: 2, digits: "8901234567890" }]));
  assert.ok(r.checks.some(c => c.rule === "BARCODE_CHECKSUM" && c.state === "PASS"));
});