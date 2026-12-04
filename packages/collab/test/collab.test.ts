import { test } from "node:test";
import assert from "node:assert/strict";
import { applyFeedback, correctedRender, MAX_OFFSET, reorderFromSnapshot, diffDocuments, extractMentions, postComment, resolveComment, recordApproval, latestDecision, PLANS, balanceOf, spendCredits, grantCredits, commissionInr, conversionRates, applyPayment, checkoutItem } from "../src/index.ts";
import { createDesignDocument, bumpVersion, type DesignDocument } from "@packforge/shared";

test("color feedback: EMA blends and clamps", () => {
  let cal = { brightness: 0, saturation: 0 };
  cal = applyFeedback(cal, { orderId: "o1", designVersionHash: "h", observedBrightnessDelta: 0.2, observedSaturationDelta: 0 });
  assert.ok(Math.abs(cal.brightness - 0.06) < 1e-9);
  for (let i = 0; i < 20; i++) cal = applyFeedback(cal, { orderId: "o" + i, designVersionHash: "h", observedBrightnessDelta: 1, observedSaturationDelta: 0 });
  assert.ok(Math.abs(cal.brightness) <= MAX_OFFSET + 1e-9, "clamped to " + cal.brightness);
});
test("render correction shifts channels toward print parity", () => {
  const out = correctedRender([128, 128, 128], { brightness: 0.1, saturation: 0 });
  assert.ok(out[0]! > 128 && out[0]! <= 255);
});
test("reorder: hash pin verified, restore forks new version", () => {
  const d1 = createDesignDocument("d", "p", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350);
  const restored = reorderFromSnapshot(d1, { pinnedVersionHash: d1.versionHash, qty: 5000 });
  assert.equal(restored.version, 2);
  assert.equal(restored.parentVersionHash, d1.versionHash);
  assert.throws(() => reorderFromSnapshot(d1, { pinnedVersionHash: "wrong", qty: 1 }), /mismatch/);
});
test("diff detects material, param, text and position changes", () => {
  const a = createDesignDocument("d", "p", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350);
  const b = bumpVersion(a, (d) => {
    d.materials.gsm = 400; d.params.L = 100;
    d.panels = [{ panelId: "front", graphics: [], texts: [{ id: "t1", role: "brand", text: "NEW", x: 12, y: 12, fontSizeMm: 6, fontFamily: "Inter", anchor: "start", color: "#000" }], finishes: [] }];
  });
  const df = diffDocuments(a, b);
  assert.ok(df.materialChanged);
  assert.deepEqual(df.paramsChanged, ["L"]);
  assert.ok(df.textChanges.some(c => c.field === "added" && c.textId === "t1"));
  assert.ok(diffDocuments(b, a).textChanges.some(c => c.field === "deleted" && c.textId === "t1"));
});
test("comments: mentions extracted, anchors validated, resolve idempotent-guard", () => {
  assert.deepEqual(extractMentions("hey @priya and @design-lead, cc @priya"), ["priya", "design-lead"]);
  const c = postComment({ id: "c1", designVersionHash: "h", authorId: "u1", body: "Foil looks thin @priya", anchor: { kind: "panel2d", panelId: "front", x: 10, y: 20 }, createdAtIso: "now" });
  assert.deepEqual(c.mentions, ["priya"]);
  assert.throws(() => postComment({ ...c, id: "c2", body: "x", anchor: { kind: "panel2d" } }));
  const r = resolveComment(c, "u2");
  assert.equal(r.status, "resolved");
  assert.throws(() => resolveComment(r, "u2"));
});
test("approvals: role-gated, append-only, latest wins", () => {
  let trail: ReturnType<typeof recordApproval> = [];
  assert.throws(() => recordApproval(trail, { decision: "approved", designVersionHash: "h", actorId: "v", actorRole: "Viewer", atIso: "t" }));
  trail = recordApproval(trail, { decision: "changes-requested", designVersionHash: "h", actorId: "e", actorRole: "Editor", note: "fix kerning", atIso: "t1" });
  trail = recordApproval(trail, { decision: "approved", designVersionHash: "h", actorId: "o", actorRole: "Owner", atIso: "t2" });
  assert.equal(trail.length, 2);
  assert.equal(latestDecision(trail, "h"), "approved");
  assert.equal(latestDecision(trail, "other"), null);
});
test("credit ledger: double-entry, overdraft refused, balance derived", () => {
  let led: ReturnType<typeof grantCredits> = [];
  led = grantCredits(led, "org1", "subscription_grant", PLANS.PRO!.monthlyCredits, "e1");
  assert.equal(balanceOf(led, "org1"), 500);
  led = spendCredits(led, "org1", "generation", "job1", "e2");
  led = spendCredits(led, "org1", "render", "job2", "e3");
  assert.equal(balanceOf(led, "org1"), 488);
  assert.equal(balanceOf(led, "org2"), 0, "orgs isolated");
  assert.throws(() => spendCredits([], "org2", "export", "j", "e9"), /insufficient/);
  for (const e of led) assert.equal(e.balanceAfter, e.credit - e.debit + (led[led.indexOf(e) - 1]?.balanceAfter ?? 0));
});
test("commission: 5pct default, guardrails", () => {
  assert.equal(commissionInr(14.5, 5000), 3625);
  assert.throws(() => commissionInr(10, 100, 25));
});
test("funnel rates sane", () => {
  const rates = conversionRates({ projects: 100, designs: 80, exports: 40, rfqs: 20, quotes: 12, orders: 6 });
  assert.equal(rates[0]!.pct, 80);
  assert.equal(rates[rates.length - 1]!.pct, 50);
});
test("payments: packs and plans map to ledger grants and plan changes", () => {
  const free = { planCode: "FREE", subscriptionRef: null };
  const pack = applyPayment(free, { kind: "credit_pack", orgId: "o", packCode: "CREDITS_100", amountPaise: 49900, currency: "inr", paymentRef: "pi_1" });
  assert.deepEqual(pack, { planCode: "FREE", subscriptionRef: null, grant: { reason: "purchase", amount: 100, refId: "pi_1" } });
  assert.throws(() => applyPayment(free, { kind: "credit_pack", orgId: "o", packCode: "CREDITS_100", amountPaise: 100, currency: "INR", paymentRef: "pi_2" }), /price is 49900/);
  assert.throws(() => applyPayment(free, { kind: "credit_pack", orgId: "o", packCode: "CREDITS_100", amountPaise: 49900, currency: "USD", paymentRef: "pi_3" }), /INR/);
  assert.throws(() => applyPayment(free, { kind: "credit_pack", orgId: "o", packCode: "NOPE", amountPaise: 1, currency: "INR", paymentRef: "pi_4" }), /unknown credit pack/);

  const pro = applyPayment(free, { kind: "plan_paid", orgId: "o", planCode: "PRO", subscriptionRef: "sub_1", paymentRef: "in_1" });
  assert.deepEqual(pro, { planCode: "PRO", subscriptionRef: "sub_1", grant: { reason: "subscription_grant", amount: PLANS.PRO!.monthlyCredits, refId: "in_1" } });
  assert.throws(() => applyPayment(free, { kind: "plan_paid", orgId: "o", planCode: "FREE", subscriptionRef: "s", paymentRef: "p" }), /not a paid plan/);

  const onPro = { planCode: "PRO", subscriptionRef: "sub_2" };
  const stale = applyPayment(onPro, { kind: "plan_ended", orgId: "o", subscriptionRef: "sub_1" });
  assert.equal(stale.planCode, "PRO");
  assert.match(stale.ignored ?? "", /not the org's active subscription/);
  assert.deepEqual(applyPayment(onPro, { kind: "plan_ended", orgId: "o", subscriptionRef: "sub_2" }), { planCode: "FREE", subscriptionRef: null });

  assert.throws(() => checkoutItem(), /exactly one/);
  assert.throws(() => checkoutItem("CREDITS_100", "PRO"), /exactly one/);
  assert.equal(grantCredits([], "o", "purchase", 5, "e1", "pi_9")[0]!.refId, "pi_9");
});
