// Procurement state machines (spec 5.11). Illegal transitions THROW - the
// API layer maps these to 409s. Award pins the design version hash (Law #7).
import { MILESTONE_ORDER, type Milestone, type ProductionOrder, type Quote, type Rfq, type SampleOrder } from "./types.ts";

export function inviteFactories(rfq: Rfq, factoryIds: string[]): Rfq {
  if (rfq.status !== "draft" && rfq.status !== "invited") throw new Error("cannot invite from status " + rfq.status);
  if (factoryIds.length === 0) throw new Error("invite at least one factory");
  return { ...rfq, invitedFactoryIds: [...new Set([...rfq.invitedFactoryIds, ...factoryIds])], status: "invited" };
}

export function submitQuote(rfq: Rfq, quote: Omit<Quote, "status">): Quote {
  if (rfq.status !== "invited" && rfq.status !== "quoting") throw new Error("rfq not open for quotes");
  if (!rfq.invitedFactoryIds.includes(quote.factoryId)) throw new Error("factory was not invited");
  if (quote.unitPriceInr <= 0) throw new Error("unit price must be positive");
  return { ...quote, status: "submitted" };
}

export function awardQuote(rfq: Rfq, quote: Quote): { rfq: Rfq; order: ProductionOrder } {
  if (quote.status !== "submitted") throw new Error("only submitted quotes can be awarded");
  if (!rfq.invitedFactoryIds.includes(quote.factoryId)) throw new Error("quote from uninvited factory");
  const order: ProductionOrder = {
    id: "po-" + quote.id,
    quoteId: quote.id,
    designVersionHash: rfq.designVersionHash,
    qty: rfq.qty,
    escrowStatus: "none",
    milestonesCompleted: [],
  };
  return { rfq: { ...rfq, status: "awarded" }, order };
}

export function fundEscrow(o: ProductionOrder): ProductionOrder {
  if (o.escrowStatus !== "none") throw new Error("escrow already " + o.escrowStatus);
  return { ...o, escrowStatus: "funded" };
}

export function advanceMilestone(o: ProductionOrder, m: Milestone): ProductionOrder {
  const idx = MILESTONE_ORDER.indexOf(m);
  if (idx === -1) throw new Error("unknown milestone");
  if (o.milestonesCompleted.includes(m)) throw new Error("milestone already completed");
  if (idx !== o.milestonesCompleted.length) throw new Error("milestones must follow order; next is " + MILESTONE_ORDER[o.milestonesCompleted.length]);
  return { ...o, milestonesCompleted: [...o.milestonesCompleted, m] };
}

export function releaseEscrow(o: ProductionOrder): ProductionOrder {
  if (o.escrowStatus !== "funded") throw new Error("escrow not funded");
  if (o.milestonesCompleted[MILESTONE_ORDER.length - 1] !== "dispatched") throw new Error("release only after dispatch");
  return { ...o, escrowStatus: "released" };
}

export function requestSample(quote: Quote, address: string): SampleOrder {
  if (quote.status !== "submitted") throw new Error("samples only against submitted quotes");
  if (!address.trim()) throw new Error("delivery address required");
  return { id: "smp-" + quote.id, quoteId: quote.id, address, status: "requested" };
}

export function shipSample(s: SampleOrder, trackingCode: string): SampleOrder {
  if (s.status !== "requested") throw new Error("sample not awaiting shipment");
  return { ...s, status: "shipped", trackingCode };
}

export function deliverSample(s: SampleOrder): SampleOrder {
  if (s.status !== "shipped") throw new Error("sample not in transit");
  return { ...s, status: "delivered" };
}