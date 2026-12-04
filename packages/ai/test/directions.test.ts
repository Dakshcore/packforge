import { test } from "node:test";
import assert from "node:assert/strict";
import { MockProvider } from "../src/mock-provider.ts";
import { generateDirectionSet } from "../src/directions.ts";
import { styleTraits } from "../src/prompts.ts";

const REQ = {
  productName: "Ashwagandha Gummies", category: "supplement",
  brandPalette: ["#f2ead9", "#23301c", "#c96f4a"],
  toneWords: ["calm", "earthy"], minimalism: 50, count: 8, baseSeed: 42,
};
test("direction set: 6-10, sorted along style axis, rationales present", async () => {
  const dirs = await generateDirectionSet(new MockProvider(), REQ);
  assert.ok(dirs.length >= 6 && dirs.length <= 10);
  for (let i = 1; i < dirs.length; i++) {
    assert.ok(dirs[i]!.minimalism >= dirs[i - 1]!.minimalism);
  }
  for (const d of dirs) assert.ok(d.rationale.length > 10);
});
test("same seed reproduces identical artwork SVG", async () => {
  const p = new MockProvider();
  const dirs = await p.generateDirections(REQ);
  const artReq = { direction: dirs[0]!, panelId: "front", role: "body", widthMm: 90, heightMm: 150, productName: "X" };
  const a1 = await p.generatePanelArtwork(artReq);
  const a2 = await p.generatePanelArtwork(artReq);
  assert.equal(a1, a2);
  assert.ok(a1.startsWith("<svg"));
});
test("style slider maps to monotone traits", () => {
  const lo = styleTraits(10);
  const hi = styleTraits(90);
  assert.ok(lo.whitespaceRatio > hi.whitespaceRatio);
  assert.ok(lo.ornamentDensity < hi.ornamentDensity);
  assert.equal(lo.leading, "typographic");
  assert.equal(hi.leading, "photography");
});
test("copy assistant returns requested count", async () => {
  const tags = await new MockProvider().generateCopy({ productName: "X", toneWords: ["calm"], kind: "tagline", count: 2 });
  assert.equal(tags.length, 2);
});