import { test } from "node:test";
import assert from "node:assert/strict";
import { SEED_FACTORIES, validateRegistration, adminVerify, matchFactories, explainMatch, inviteFactories, submitQuote, awardQuote, requestSample, shipSample, deliverSample, fundEscrow, advanceMilestone, releaseEscrow, haversineKm } from "../src/index.ts";
import type { Rfq, Quote } from "../src/index.ts";

const RFQ: Rfq = { id: "rfq1", designVersionHash: "abc12345", qty: 5000, targetUnitPriceInr: 18, deadlineIso: "2027-01-31", questions: [], invitedFactoryIds: [], status: "draft" };
test("registration format validation catches bad GSTIN/Udyam", () => {
  const good = validateRegistration(SEED_FACTORIES[0]!);
  assert.deepEqual(good, []);
  const bad = validateRegistration({ gstin: "BAD", udyamReg: "XYZ" });
  assert.equal(bad.length, 2);
});
test("admin verification gates on docs + valid registrations", () => {
  assert.throws(() => adminVerify(SEED_FACTORIES[0]!, "admin", false));
  const v = adminVerify(SEED_FACTORIES[0]!, "admin", true);
  assert.equal(v.status, "verified");
  assert.equal(SEED_FACTORIES[0]!.status, "pending", "original untouched");
  assert.throws(() => adminVerify({ ...SEED_FACTORIES[0]!, gstin: "BAD" }, "admin", true));
});
test("matching ranks eligible offset factory first with explanation", () => {
  const verified = SEED_FACTORIES.map(f => adminVerify(f, "admin", true));
  const res = matchFactories({ process: "offset", substrate: "SBS", sheetW: 700, sheetH: 500, qty: 5000, finishes: ["foil"], certificationsRequired: ["FSSAI-grade"], dielineFamily: "tuck-end", near: { lat: 28.7, lng: 77.1, radiusKm: 500 } }, verified);
  assert.equal(res[0]!.factory.id, "fac-delhi-offset");
  assert.ok(res[0]!.eligible);
  const expl = explainMatch(res[0]!);
  assert.ok(expl.startsWith("Matched:"));
  assert.ok(expl.includes("offset press"));
});
test("disqualification explains misses", () => {
  const res = matchFactories({ process: "gravure", substrate: "MONO_PE", sheetW: 800, sheetH: 600, qty: 100, finishes: [], certificationsRequired: [], dielineFamily: "pouch" }, SEED_FACTORIES.map(f => adminVerify(f, "a", true)));
  assert.ok(res.every(r => !r.eligible));
  assert.ok(explainMatch(res[0]!).includes("not eligible"));
});
test("haversine sanity: Delhi to Ahmedabad ~ 770-800km", () => {
  const d = haversineKm(SEED_FACTORIES[0]!.location, SEED_FACTORIES[1]!.location);
  assert.ok(d > 700 && d < 850, "got " + d);
});
test("full procurement loop: invite -> quote -> award -> escrow -> milestones -> release", () => {
  const invited = inviteFactories(RFQ, ["fac-delhi-offset"]);
  assert.equal(invited.status, "invited");
  const quote: Quote = submitQuote(invited, { id: "q1", rfqId: "rfq1", factoryId: "fac-delhi-offset", unitPriceInr: 14.5, toolingCostInr: 4500, leadTimeDays: 12, sampleCostInr: 500, terms: "50% advance" });
  assert.equal(quote.status, "submitted");
  assert.throws(() => submitQuote(invited, { ...quote, id: "q2", factoryId: "outsider" }));
  const { rfq: awarded, order } = awardQuote(invited, quote);
  assert.equal(awarded.status, "awarded");
  assert.equal(order.designVersionHash, "abc12345");
  const funded = fundEscrow(order);
  assert.throws(() => advanceMilestone(funded, "printing"), /order/);
  let o = funded;
  for (const m of ["artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched"] as const) o = advanceMilestone(o, m);
  const released = releaseEscrow(o);
  assert.equal(released.escrowStatus, "released");
});
test("sample order lifecycle + early escrow release rejected", () => {
  const invited = inviteFactories(RFQ, ["fac-delhi-offset"]);
  const quote = submitQuote(invited, { id: "q9", rfqId: "rfq1", factoryId: "fac-delhi-offset", unitPriceInr: 15, toolingCostInr: 4500, leadTimeDays: 10, sampleCostInr: 400, terms: "net-30" });
  const s0 = requestSample(quote, "12, Kirti Nagar, Delhi");
  assert.equal(s0.status, "requested");
  assert.throws(() => deliverSample(s0));
  const s1 = shipSample(s0, "BLUEDART-12345");
  assert.equal(s1.trackingCode, "BLUEDART-12345");
  const s2 = deliverSample(s1);
  assert.equal(s2.status, "delivered");
  const { order } = awardQuote(invited, quote);
  const funded = fundEscrow(order);
  assert.throws(() => releaseEscrow(funded), /dispatch/);
});