import { test } from "node:test";
import assert from "node:assert/strict";
import { instantiate } from "@packforge/dielines";
import { placeMandatoryElements, safeZone, rectsOverlap, panelBounds, minLetterHeightMm } from "../src/engine.ts";
import type { TextElement } from "@packforge/shared";

function elemRect(e: TextElement) { return { x: e.x, y: e.y, w: e.fontSizeMm * 0.58 * e.text.length, h: e.fontSizeMm * 1.25 }; }
test("mandatory elements land inside safe zones, collision-free", () => {
  const g = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  const els = placeMandatoryElements(g, { fontFamily: "Inter" });
  assert.ok(els.length >= 10, "got " + els.length);
  const zones = new Map(g.panels.map(p => [p.id, safeZone(p)] as const));
  for (const e of els) {
    const z = zones.get(e.id.split("-")[1]!);
    const r = elemRect(e);
    const inside = [...zones.values()].some(z => r.x >= z.x - 0.01 && r.y >= z.y - 0.01 && r.x + r.w <= z.x + z.w + 0.01 && r.y + r.h <= z.y + z.h + 0.01);
    assert.ok(inside, "outside safe zone: " + e.id);
  }
  for (let i = 0; i < els.length; i++) {
    for (let j = i + 1; j < els.length; j++) {
      const a = elemRect(els[i]!), b = elemRect(els[j]!);
      if (els[i]!.id.split("-")[1] === els[j]!.id.split("-")[1]) {
        assert.ok(!rectsOverlap(a, b), "overlap: " + els[i]!.id + " vs " + els[j]!.id);
      }
    }
  }
});
test("letter-height ladder is monotone", () => {
  assert.ok(minLetterHeightMm(5000) <= minLetterHeightMm(20000));
  assert.ok(minLetterHeightMm(20000) <= minLetterHeightMm(200000));
});
test("overrides flow through to text", () => {
  const g = instantiate("MAILER", { L: 220, W: 160, H: 60 }).graph;
  const els = placeMandatoryElements(g, { fontFamily: "Inter", overrides: { brand: "ACME Ayurveda" } });
  assert.ok(els.some(e => e.text === "ACME Ayurveda"));
});