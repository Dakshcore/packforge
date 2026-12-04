import { test } from "node:test";
import assert from "node:assert/strict";
import { validateBrief, detectBriefConflicts } from "../src/schema/brief.ts";

const valid = {
  productName: "Ashwagandha Gummies 60ct",
  category: "supplement",
  dimensions: { lMm: 90, wMm: 40, hMm: 150 },
  fragile: false,
  storage: "ambient",
  channel: "retail_shelf",
  targetUnitCostInr: 18,
  quantityTiers: [100, 500, 1000],
  style: { minimalism: 35, moodChips: ["ayurvedic", "premium"], styleTransferOnly: true },
  clarifications: [],
};

test("valid brief passes schema", () => {
  const r = validateBrief(valid);
  assert.equal(r.ok, true);
});

test("bad category and negative cost fail with paths", () => {
  const r = validateBrief({ ...valid, category: "weapons", targetUnitCostInr: -5 });
  assert.equal(r.ok, false);
  if (!r.ok) {
    assert.ok(r.errors.some(e => e.path === "$.category"));
    assert.ok(r.errors.some(e => e.path === "$.targetUnitCostInr"));
  }
});

test("oversize fill volume triggers clarification", () => {
  const r = validateBrief({ ...valid, fillVolumeMl: 500 });
  assert.equal(r.ok, true);
  if (r.ok) {
    const conflicts = detectBriefConflicts(r.value);
    assert.ok(conflicts.length > 0 && conflicts[0]!.includes("500 ml"));
  }
});

test("string length bounds enforced", () => {
  const r = validateBrief({ ...valid, productName: "" });
  assert.equal(r.ok, false);
});
