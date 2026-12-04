import { test } from "node:test";
import assert from "node:assert/strict";
import { estimateCost, sustainabilityScore, materialSwap, SUBSTRATES } from "../src/index.ts";

const INPUT = {
  templateCode: "STE", params: { L: 90, W: 40, H: 150 }, substrate: "SBS", gsm: 350,
  colors: 4, finishes: ["foil" as const], qtyTiers: [100, 500, 1000, 5000, 25000],
  targetUnitCostInr: 18,
};
test("unit price falls as qty rises; tooling amortizes", () => {
  const tiers = estimateCost(INPUT);
  assert.equal(tiers.length, 5);
  for (let i = 1; i < tiers.length; i++) {
    assert.ok(tiers[i]!.unitPriceInr < tiers[i - 1]!.unitPriceInr, "tier " + i);
  }
  assert.ok(tiers[0]!.breakdown.dieToolingInr > tiers[4]!.breakdown.dieToolingInr * 100);
});

test("over-target flag fires at low tiers", () => {
  const tiers = estimateCost(INPUT);
  assert.ok(tiers[0]!.overTarget);
  assert.ok(!tiers[tiers.length - 1]!.overTarget);
});
test("sustainability: kraft beats metallized; suggestions fire", () => {
  const kraft = sustainabilityScore("KRAFT", 4);
  const met = sustainabilityScore("MET_PET", 4);
  assert.ok(kraft.score > met.score + 20);
  assert.ok(met.suggestions.length >= 2);
  assert.ok(kraft.score <= 100);
});
test("material swap: kraft cheaper + greener than SBS", () => {
  const tiers = estimateCost(INPUT);
  const swap = materialSwap({ substrate: "SBS", unitPriceInr: tiers[2]!.unitPriceInr, colors: 4 }, "KRAFT");
  assert.ok(swap.deltaInr < 0);
  assert.ok(swap.deltaScore > 0);
});
test("unknown substrate throws", () => {
  assert.throws(() => estimateCost({ ...INPUT, substrate: "UNOBTAINIUM" }));
  assert.ok(SUBSTRATES.SBS!.pricePerKgInr > 0);
});