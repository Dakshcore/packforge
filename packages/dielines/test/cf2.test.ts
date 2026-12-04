import { test } from "node:test";
import assert from "node:assert/strict";
import { instantiate, toCf2 } from "../src/index.ts";

test("CF2: header records + one LI per cut/crease segment", () => {
  const g = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  const txt = toCf2(g, "demo-order");
  const lines = txt.trim().split(/\r?\n/);
  assert.equal(lines[0], "RE,1");
  assert.ok(lines.some(l => l.startsWith("UN,3,4,1,MM")));
  assert.ok(lines.some(l => l.startsWith("OI,demo-order")));
  const liCut = lines.filter(l => l.endsWith(",CV")).length;
  const liCrease = lines.filter(l => l.endsWith(",CR")).length;
  const cutSegs = g.cutLoops.reduce((n, lp) => n + lp.length, 0);
  assert.equal(liCut, cutSegs);
  assert.equal(liCrease, g.creases.length);
});