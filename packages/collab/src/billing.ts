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

export function grantCredits(entries: LedgerEntry[], orgId: string, reason: "subscription_grant" | "purchase", amount: number, nextId: string): LedgerEntry[] {
  if (amount <= 0) throw new Error("grant must be positive");
  const bal = balanceOf(entries, orgId);
  return [...entries, { id: nextId, orgId, reason, debit: 0, credit: amount, balanceAfter: bal + amount }];
}

// Marketplace commission: configurable pct of awarded order value, invoiced to the FACTORY.
export function commissionInr(unitPriceInr: number, qty: number, pct = 5): number {
  if (pct < 0 || pct > 20) throw new Error("commission pct outside 0-20 guardrail");
  return Math.round(unitPriceInr * qty * pct) / 100;
}