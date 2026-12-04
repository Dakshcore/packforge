// Golden tests: hand-derived expectations, independent of impl arithmetic.
import { test } from "node:test";
import assert from "node:assert/strict";
import { instantiate, sheetBounds } from "../src/index.ts";

const eq = (a: number, b: number): void => assert.equal(Math.round(a * 100), Math.round(b * 100));

test("STE 90x40x150: sheet bounds and census", () => {
  const g = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  const sb = sheetBounds(g);
  eq(sb.minX, 0); eq(sb.minY, -38.5); eq(sb.maxX, 276); eq(sb.maxY, 188.5);
  assert.equal(g.panels.length, 13);
  assert.equal(g.creases.length, 12);
});

test("STE 90x40x150: key panel vertices", () => {
  const g = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  const front = g.panels.find(p => p.id === "front")!;
  eq(front.polygon[0]!.x, 56); eq(front.polygon[0]!.y, 0);
  eq(front.polygon[2]!.x, 146); eq(front.polygon[2]!.y, 150);
  const tuck = g.panels.find(p => p.id === "tuck-top-front")!;
  // Upward flaps are CCW on disk (BLOCKERS B3/E2): [hinge-a, hinge-b, outer-b, outer-a].
  eq(tuck.polygon[2]!.y, 188.5);
  const dust = g.panels.find(p => p.id === "dust-top-left")!;
  eq(dust.polygon[2]!.y, 180);
});

test("MAILER 220x160x60: sheet bounds and census", () => {
  const g = instantiate("MAILER", { L: 220, W: 160, H: 60 }).graph;
  const sb = sheetBounds(g);
  eq(sb.minX, -60); eq(sb.minY, -60); eq(sb.maxX, 280); eq(sb.maxY, 418);
  assert.equal(g.panels.length, 7);
  assert.equal(g.creases.length, 6);
});

test("RSC 300x200x150: sheet bounds and census", () => {
  const g = instantiate("RSC", { L: 300, W: 200, H: 150 }).graph;
  const sb = sheetBounds(g);
  eq(sb.minX, 0); eq(sb.minY, -100); eq(sb.maxX, 1035); eq(sb.maxY, 250);
  assert.equal(g.panels.length, 13);
  assert.equal(g.creases.length, 12);
});

test("graphHash deterministic across instances", () => {
  const a = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  const b = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  assert.equal(JSON.stringify(a), JSON.stringify(b));
});
