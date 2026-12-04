// Structural property tests for the seven new templates: valid winding, sane
// sheet bounds, fold-tree connectivity (single root reaches every panel).
import { test } from "node:test";
import assert from "node:assert/strict";
import { instantiate, sheetBounds, type PanelGraph } from "../src/index.ts";

function assertConnected(g: PanelGraph): void {
  const children = new Set(g.creases.map(c => c.childId));
  const roots = g.panels.filter(p => !children.has(p.id));
  assert.ok(roots.length >= 1, "has root panel(s)");
  const reached = new Set<string>(roots.map(r => r.id));
  let grew = true;
  while (grew) {
    grew = false;
    for (const c of g.creases) {
      if (reached.has(c.parentId) && !reached.has(c.childId)) { reached.add(c.childId); grew = true; }
    }
  }
  assert.equal(reached.size, g.panels.length, "fold tree reaches every panel");
}

const CASES: Array<[string, Record<string, number>]> = [
  ["RTE", { L: 90, W: 40, H: 150 }],
  ["RTE", { L: 100, W: 60, H: 200, boardThickness: 0.6 }],
  ["AUTO_BOTTOM", { L: 90, W: 40, H: 150 }],
  ["AUTO_BOTTOM", { L: 120, W: 50, H: 180 }],
  ["TRAY", { L: 300, W: 200, H: 150 }],
  ["TRAY", { L: 120, W: 90, H: 40 }],
  ["TWO_PIECE", { L: 100, W: 80, H: 120 }],
  ["TWO_PIECE", { L: 150, W: 100, H: 90, lidWallFraction: 0.5 }],
  ["SLEEVE", { L: 200, W: 120, bandHeight: 80 }],
  ["SLEEVE", { L: 60, W: 40, bandHeight: 30, overlap: 16 }],
  ["POUCH", { width: 100, height: 150 }],
  ["POUCH", { width: 80, height: 120, sealBand: 12 }],
  ["LABEL", { diameter: 64, height: 90 }],
  ["LABEL", { wrapWidth: 200, height: 120 }],
];

for (const [code, params] of CASES) {
  test(code + " " + JSON.stringify(params) + ": structure valid", () => {
    const inst = instantiate(code, params);
    const g = inst.graph;
    assert.ok(inst.issues.filter(i => i.severity === "error").length === 0,
      "no errors: " + JSON.stringify(inst.issues));
    assertConnected(g);
    const sb = sheetBounds(g);
    assert.ok(sb.maxX > sb.minX && sb.maxY > sb.minY, "non-empty sheet");
    assert.ok(g.cutLoops.length >= 1, "has cut loop(s)");
    assert.ok(g.panels.length >= 2, "has panels");
    for (const p of g.panels) {
      assert.ok(p.polygon.length >= 3, "panel " + p.id + " is a polygon");
    }
  });
}

test("LABEL requires wrapWidth or diameter", () => {
  assert.throws(() => instantiate("LABEL", { height: 90 }));
});

test("SLEEVE undersized lap errors", () => {
  const inst = instantiate("SLEEVE", { L: 200, W: 120, bandHeight: 80, overlap: 10 });
  assert.ok(inst.issues.some(i => i.rule === "MIN_LAP" && i.severity === "error"));
});
