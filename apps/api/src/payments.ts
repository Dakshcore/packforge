// Payment gateways (B10, D67): webhook signature checks, mapping gateway events
// onto the collab PaymentEvent shape, and creating checkouts. What a payment buys
// is decided by applyPayment in packages/collab/src/billing.ts, not here.
import { createHmac, timingSafeEqual } from "node:crypto";
import { HttpException } from "@nestjs/common";
import type { CreditPack, PaymentEvent, Plan } from "@packforge/collab";

export type Provider = "stripe" | "razorpay";
// What a verified webhook means for us: an event id (for replay checks), its type,
// and either a payment event to apply or the reason it is ignored.
export interface ParsedWebhook { eventId: string; type: string; event: PaymentEvent | null; ignored?: string }

const env = (name: string): string => (process.env[name] ?? "").trim();
const hmacHex = (secret: string, data: string | Buffer): string => createHmac("sha256", secret).update(data).digest("hex");
function sameHex(a: string, b: string): boolean {
  const x = Buffer.from(a, "utf8"), y = Buffer.from(b, "utf8");
  return x.length === y.length && timingSafeEqual(x, y);
}

export function webhookSecret(provider: Provider): string | null {
  return env(provider === "stripe" ? "STRIPE_WEBHOOK_SECRET" : "RAZORPAY_WEBHOOK_SECRET") || null;
}

// Stripe-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "t.body">[,v1=...].
// Signatures older than the tolerance are refused, so a captured request cannot be replayed later.
export function verifyStripe(raw: Buffer, header: string, secret: string, nowSec = Math.floor(Date.now() / 1000), toleranceSec = 300): string | null {
  const parts = header.split(",").map(p => p.trim().split("=") as [string, string?]);
  const t = Number(parts.find(([k]) => k === "t")?.[1]);
  const sigs = parts.filter(([k, v]) => k === "v1" && v).map(([, v]) => v!);
  if (!Number.isInteger(t) || sigs.length === 0) return "malformed Stripe-Signature header";
  if (Math.abs(nowSec - t) > toleranceSec) return "signature timestamp outside the " + toleranceSec + "s tolerance";
  const expected = hmacHex(secret, t + "." + raw.toString("utf8"));
  return sigs.some(s => sameHex(s, expected)) ? null : "signature does not match";
}

// X-Razorpay-Signature: hex HMAC-SHA256 of the raw body with the webhook secret.
export function verifyRazorpay(raw: Buffer, header: string, secret: string): string | null {
  if (!header) return "missing X-Razorpay-Signature header";
  return sameHex(header.trim(), hmacHex(secret, raw)) ? null : "signature does not match";
}

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === "object" && !Array.isArray(v) ? v as Obj : {});
const str = (v: unknown): string => (typeof v === "string" ? v : "");
const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : NaN);

// Stripe: one-time packs complete in checkout.session.completed; every paid
// subscription invoice (first and renewals) is invoice.paid. Subscription-mode
// checkout sessions are ignored so the first period is not granted twice.
export function parseStripe(body: Obj): ParsedWebhook {
  const eventId = str(body.id), type = str(body.type);
  const o = obj(obj(body.data).object);
  const base = { eventId, type };
  if (type === "checkout.session.completed") {
    if (str(o.mode) !== "payment") return { ...base, event: null, ignored: "subscription checkouts are applied from invoice.paid" };
    if (str(o.payment_status) !== "paid") return { ...base, event: null, ignored: "payment_status is " + str(o.payment_status) };
    const md = obj(o.metadata);
    return { ...base, event: {
      kind: "credit_pack", orgId: str(md.orgId) || str(o.client_reference_id), packCode: str(md.packCode),
      amountPaise: num(o.amount_total), currency: str(o.currency), paymentRef: str(o.payment_intent) || str(o.id),
    } };
  }
  if (type === "invoice.paid") {
    // Newer API versions moved subscription details under invoice.parent.
    const details = obj(obj(o.parent).subscription_details ?? o.subscription_details);
    const subscriptionRef = str(details.subscription) || str(o.subscription);
    const md = obj(details.metadata);
    if (!subscriptionRef) return { ...base, event: null, ignored: "invoice is not for a subscription" };
    return { ...base, event: { kind: "plan_paid", orgId: str(md.orgId), planCode: str(md.planCode), subscriptionRef, paymentRef: str(o.id) } };
  }
  if (type === "customer.subscription.deleted") {
    return { ...base, event: { kind: "plan_ended", orgId: str(obj(o.metadata).orgId), subscriptionRef: str(o.id) } };
  }
  return { ...base, event: null, ignored: "event type not handled" };
}

// Razorpay: packs are orders, applied on order.paid (the order carries our notes);
// plans are subscriptions, applied on subscription.charged for every paid cycle.
export function parseRazorpay(body: Obj, eventId: string): ParsedWebhook {
  const type = str(body.event);
  const p = obj(body.payload);
  const payment = obj(obj(p.payment).entity), order = obj(obj(p.order).entity), sub = obj(obj(p.subscription).entity);
  const base = { eventId, type };
  if (type === "order.paid") {
    const notes = obj(order.notes);
    return { ...base, event: {
      kind: "credit_pack", orgId: str(notes.orgId), packCode: str(notes.packCode),
      amountPaise: num(order.amount_paid), currency: str(order.currency), paymentRef: str(payment.id) || str(order.id),
    } };
  }
  if (type === "subscription.charged") {
    const notes = obj(sub.notes);
    return { ...base, event: { kind: "plan_paid", orgId: str(notes.orgId), planCode: str(notes.planCode), subscriptionRef: str(sub.id), paymentRef: str(payment.id) } };
  }
  if (type === "subscription.cancelled" || type === "subscription.completed" || type === "subscription.halted") {
    return { ...base, event: { kind: "plan_ended", orgId: str(obj(sub.notes).orgId), subscriptionRef: str(sub.id) } };
  }
  return { ...base, event: null, ignored: "event type not handled" };
}

// ---------- checkout ----------
export type CheckoutItem = { kind: "pack"; pack: CreditPack } | { kind: "plan"; plan: Plan };
const notConfigured = (what: string): HttpException => new HttpException(what + " is not configured; no payment was started", 501);

async function gateway(url: string, init: RequestInit, name: string): Promise<Obj> {
  let res: Response;
  try {
    res = await fetch(url, { ...init, signal: AbortSignal.timeout(20000) });
  } catch (e) {
    throw new HttpException(name + " unreachable: " + (e as Error).message, 502);
  }
  const data = obj(await res.json().catch(() => ({})));
  if (!res.ok) throw new HttpException(name + " refused the checkout (HTTP " + res.status + "): " + str(obj(data.error).message || obj(data.error).description), 502);
  return data;
}

// Stripe Checkout with inline prices, so no products need to exist in the Stripe
// dashboard. Org and item travel in metadata and come back in the webhook.
export async function stripeCheckout(orgId: string, item: CheckoutItem): Promise<{ provider: Provider; id: string; url: string }> {
  const key = env("STRIPE_SECRET_KEY");
  if (!key) throw notConfigured("Stripe (STRIPE_SECRET_KEY)");
  const ret = env("BILLING_RETURN_URL") || "http://localhost:3000/billing";
  const f = new URLSearchParams({
    client_reference_id: orgId, success_url: ret + "?checkout=success", cancel_url: ret + "?checkout=cancelled",
    "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": "inr",
  });
  if (item.kind === "pack") {
    f.set("mode", "payment");
    f.set("line_items[0][price_data][unit_amount]", String(item.pack.inr * 100));
    f.set("line_items[0][price_data][product_data][name]", "PackForge " + item.pack.name);
    f.set("metadata[orgId]", orgId);
    f.set("metadata[packCode]", item.pack.code);
  } else {
    f.set("mode", "subscription");
    f.set("line_items[0][price_data][unit_amount]", String(item.plan.monthlyInr * 100));
    f.set("line_items[0][price_data][recurring][interval]", "month");
    f.set("line_items[0][price_data][product_data][name]", "PackForge " + item.plan.name);
    f.set("subscription_data[metadata][orgId]", orgId);
    f.set("subscription_data[metadata][planCode]", item.plan.code);
  }
  const s = await gateway("https://api.stripe.com/v1/checkout/sessions", {
    method: "POST", headers: { authorization: "Bearer " + key, "content-type": "application/x-www-form-urlencoded" }, body: f.toString(),
  }, "Stripe");
  return { provider: "stripe", id: str(s.id), url: str(s.url) };
}

// Razorpay: a pack is an order paid through Razorpay Checkout in the browser; a
// plan is a subscription on a plan created in the Razorpay dashboard
// (RAZORPAY_PLAN_PRO, RAZORPAY_PLAN_BUSINESS hold their plan ids).
export async function razorpayCheckout(orgId: string, item: CheckoutItem): Promise<Record<string, unknown>> {
  const id = env("RAZORPAY_KEY_ID"), secret = env("RAZORPAY_KEY_SECRET");
  if (!id || !secret) throw notConfigured("Razorpay (RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET)");
  const headers = { authorization: "Basic " + Buffer.from(id + ":" + secret).toString("base64"), "content-type": "application/json" };
  if (item.kind === "pack") {
    const o = await gateway("https://api.razorpay.com/v1/orders", {
      method: "POST", headers,
      body: JSON.stringify({ amount: item.pack.inr * 100, currency: "INR", receipt: (orgId + "-" + Date.now()).slice(0, 40), notes: { orgId, packCode: item.pack.code } }),
    }, "Razorpay");
    return { provider: "razorpay", keyId: id, orderId: str(o.id), amount: num(o.amount), currency: str(o.currency) };
  }
  const planId = env("RAZORPAY_PLAN_" + item.plan.code);
  if (!planId) throw notConfigured("Razorpay plan for " + item.plan.code + " (RAZORPAY_PLAN_" + item.plan.code + ")");
  const s = await gateway("https://api.razorpay.com/v1/subscriptions", {
    method: "POST", headers, body: JSON.stringify({ plan_id: planId, total_count: 120, notes: { orgId, planCode: item.plan.code } }),
  }, "Razorpay");
  return { provider: "razorpay", keyId: id, subscriptionId: str(s.id), url: str(s.short_url) };
}
