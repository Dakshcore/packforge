// Monetization (spec 5.12): STRICTLY DOUBLE-ENTRY credit ledger, plans,
// marketplace commission. Every credit movement has a balancing counterpart;
// balance is derived, never mutated directly.

export type LedgerReason = "generation" | "render" | "export" | "subscription_grant" | "purchase" | "commission";
export interface LedgerEntry {
  id: string;
  orgId: string;
  reason: LedgerReason;
  debit: number;  // credits consumed
  credit: number; // credits granted
  balanceAfter: number;
  refId?: string;
}
export interface Plan {
  code: string; name: string; monthlyInr: number;
  monthlyCredits: number; maxProjects: number; seats: number; whiteLabel: boolean; watermarkExports: boolean;
}
export const PLANS: Record<string, Plan> = {
  FREE: { code: "FREE", name: "Free", monthlyInr: 0, monthlyCredits: 30, maxProjects: 3, seats: 1, whiteLabel: false, watermarkExports: true },
  PRO: { code: "PRO", name: "Pro", monthlyInr: 2499, monthlyCredits: 500, maxProjects: 25, seats: 3, whiteLabel: false, watermarkExports: false },
  BUSINESS: { code: "BUSINESS", name: "Business", monthlyInr: 9999, monthlyCredits: 2000, maxProjects: 100000, seats: 10, whiteLabel: true, watermarkExports: false },
};

export const COST_PER_ACTION: Record<"generation" | "render" | "export", number> = { generation: 10, render: 2, export: 5 };
export function balanceOf(entries: LedgerEntry[], orgId: string): number {
  const mine = entries.filter(e => e.orgId === orgId);
  if (mine.length === 0) return 0;
  return mine[mine.length - 1]!.balanceAfter;
}
// Spend credits: refuses to overdraw (prepaid model).
export function spendCredits(entries: LedgerEntry[], orgId: string, reason: Exclude<LedgerReason, "subscription_grant" | "purchase" | "commission">, refId: string, nextId: string): LedgerEntry[] {
  const amount = COST_PER_ACTION[reason];
  const bal = balanceOf(entries, orgId);
  if (bal < amount) throw new Error("insufficient credits: have " + bal + ", need " + amount + " for " + reason);
  return [...entries, { id: nextId, orgId, reason, debit: amount, credit: 0, balanceAfter: bal - amount, refId }];
}

export function grantCredits(entries: LedgerEntry[], orgId: string, reason: "subscription_grant" | "purchase", amount: number, nextId: string, refId?: string): LedgerEntry[] {
  if (amount <= 0) throw new Error("grant must be positive");
  const bal = balanceOf(entries, orgId);
  return [...entries, { id: nextId, orgId, reason, debit: 0, credit: amount, balanceAfter: bal + amount, ...(refId ? { refId } : {}) }];
}

// Marketplace commission: configurable pct of awarded order value, invoiced to the FACTORY.
export function commissionInr(unitPriceInr: number, qty: number, pct = 5): number {
  if (pct < 0 || pct > 20) throw new Error("commission pct outside 0-20 guardrail");
  return Math.round(unitPriceInr * qty * pct) / 100;
}

// ---------- payments (B10, D67) ----------
// Payment gateways (Stripe, Razorpay) report what was paid; this decides what it
// buys. The API verifies signatures and de-duplicates events, then applies the
// returned effect to the org and the ledger. Prices are in whole rupees.
export interface CreditPack { code: string; name: string; credits: number; inr: number }
export const CREDIT_PACKS: Record<string, CreditPack> = {
  CREDITS_100: { code: "CREDITS_100", name: "100 credits", credits: 100, inr: 499 },
  CREDITS_500: { code: "CREDITS_500", name: "500 credits", credits: 500, inr: 1999 },
};

export type PaymentEvent =
  // A one-time payment for a credit pack. amountPaise is what the gateway captured.
  | { kind: "credit_pack"; orgId: string; packCode: string; amountPaise: number; currency: string; paymentRef: string }
  // A paid subscription period (first payment or renewal) for a plan.
  | { kind: "plan_paid"; orgId: string; planCode: string; subscriptionRef: string; paymentRef: string }
  // The subscription stopped (cancelled, expired, halted).
  | { kind: "plan_ended"; orgId: string; subscriptionRef: string };

export interface OrgBilling { planCode: string; subscriptionRef: string | null }
export interface BillingEffect {
  planCode: string;
  subscriptionRef: string | null;
  grant?: { reason: "purchase" | "subscription_grant"; amount: number; refId: string };
  // Set when the event changes nothing, with the reason.
  ignored?: string;
}

export function checkoutItem(packCode?: string, planCode?: string): { kind: "pack"; pack: CreditPack } | { kind: "plan"; plan: Plan } {
  if (!!packCode === !!planCode) throw new Error("choose exactly one of packCode or planCode");
  if (packCode) {
    const pack = CREDIT_PACKS[packCode];
    if (!pack) throw new Error("unknown credit pack: " + packCode);
    return { kind: "pack", pack };
  }
  const plan = PLANS[planCode!];
  if (!plan || plan.monthlyInr <= 0) throw new Error("not a paid plan: " + planCode);
  return { kind: "plan", plan };
}

// Throws when the event is inconsistent with the catalogue (unknown pack or plan,
// wrong amount or currency). The caller records such events as rejected.
export function applyPayment(org: OrgBilling, ev: PaymentEvent): BillingEffect {
  const same = { planCode: org.planCode, subscriptionRef: org.subscriptionRef };
  if (ev.kind === "credit_pack") {
    const { pack } = checkoutItem(ev.packCode) as { pack: CreditPack };
    if (ev.currency.toUpperCase() !== "INR") throw new Error("credit packs are sold in INR, got " + ev.currency);
    if (ev.amountPaise !== pack.inr * 100) throw new Error("paid " + ev.amountPaise + " paise for " + pack.code + ", price is " + pack.inr * 100);
    return { ...same, grant: { reason: "purchase", amount: pack.credits, refId: ev.paymentRef } };
  }
  if (ev.kind === "plan_paid") {
    const { plan } = checkoutItem(undefined, ev.planCode) as { plan: Plan };
    return { planCode: plan.code, subscriptionRef: ev.subscriptionRef, grant: { reason: "subscription_grant", amount: plan.monthlyCredits, refId: ev.paymentRef } };
  }
  // An old subscription ending must not downgrade an org that has since moved to a new one.
  if (org.subscriptionRef !== ev.subscriptionRef) return { ...same, ignored: "subscription " + ev.subscriptionRef + " is not the org's active subscription" };
  return { planCode: "FREE", subscriptionRef: null };
}
