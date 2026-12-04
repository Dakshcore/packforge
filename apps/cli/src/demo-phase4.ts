// Phase 4 acceptance demo: verify 2 factories -> match -> RFQ -> quotes ->
// award -> sample -> production milestones (spec Phase-4 acceptance).
import { SEED_FACTORIES, adminVerify, matchFactories, explainMatch, inviteFactories, submitQuote, awardQuote, requestSample, shipSample, deliverSample, fundEscrow, advanceMilestone, releaseEscrow } from "@packforge/marketplace";
const verified = SEED_FACTORIES.map(f => adminVerify(f, "admin-demo", true));
console.log("== Verified suppliers ==");
for (const f of verified) console.log(" ", f.legalName, "-", f.status, "-", f.processes.join("/"));
console.log("== Match: STE carton, offset, SBS, 5k qty, foil, near Delhi ==");
const matches = matchFactories({ process: "offset", substrate: "SBS", sheetW: 700, sheetH: 500, qty: 5000, finishes: ["foil"], certificationsRequired: ["FSSAI-grade"], dielineFamily: "tuck-end", near: { lat: 28.7, lng: 77.1, radiusKm: 500 } }, verified);
for (const m of matches) console.log(" ", explainMatch(m));
const rfq = inviteFactories({ id: "rfq-demo", designVersionHash: "deadbeef", qty: 5000, deadlineIso: "2027-01-31", questions: ["Can you hold Delta-E < 2?"], invitedFactoryIds: [], status: "draft" }, matches.filter(m => m.eligible).map(m => m.factory.id));
console.log("RFQ", rfq.id, "invited:", rfq.invitedFactoryIds.join(", "));
const winner = matches[0]!.factory.id;
const quote = submitQuote(rfq, { id: "q-demo", rfqId: rfq.id, factoryId: winner, unitPriceInr: 14.5, toolingCostInr: 4500, leadTimeDays: 12, sampleCostInr: 500, terms: "50% advance, net-30" });
const sample = deliverSample(shipSample(requestSample(quote, "12, Kirti Nagar, Delhi"), "BLUEDART-12345"));
console.log("Sample", sample.status, "tracking", sample.trackingCode);
const { rfq: awarded, order } = awardQuote(rfq, quote);
console.log("Awarded. Order", order.id, "pins design", order.designVersionHash);
let o = fundEscrow(order);
for (const m of ["artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched"] as const) { o = advanceMilestone(o, m); console.log("  milestone:", m); }
const done = releaseEscrow(o);
console.log("Escrow", done.escrowStatus, "- loop complete.");