// Factory marketplace domain (spec 5.10-5.11). Supplier data is EARNED:
// self-onboarded, CSV, or partner-API with permission - never scraped.

export type PrintProcess = "offset" | "digital" | "flexo" | "gravure" | "screen" | "corrugation";

export type FactoryStatus = "pending" | "verified" | "suspended";

export type OnboardingSource = "self" | "csv_import" | "partner_api";
export interface GeoPoint { lat: number; lng: number; city: string; state: string }
export interface Factory {
  id: string;
  legalName: string;
  gstin: string;
  udyamReg: string;
  location: GeoPoint;
  processes: PrintProcess[];
  substrates: string[];
  maxSheetSizeMm: { w: number; h: number };
  minQty: number;
  certifications: string[];
  finishes: string[];
  leadTimeDays: number;
  rating: number;
  capacityPerMonth: number;
  dielineFamilies: string[];
  onboardingSource: OnboardingSource;
  status: FactoryStatus;
  description?: string;
}
export type RfqStatus = "draft" | "invited" | "quoting" | "awarded" | "closed";
export interface Rfq {
  id: string;
  designVersionHash: string; // Law #7: frozen version pin
  qty: number;
  targetUnitPriceInr?: number;
  deadlineIso: string;
  questions: string[];
  invitedFactoryIds: string[];
  status: RfqStatus;
}
export type QuoteStatus = "submitted" | "accepted" | "rejected" | "withdrawn";
export interface Quote {
  id: string; rfqId: string; factoryId: string;
  unitPriceInr: number; toolingCostInr: number; leadTimeDays: number;
  sampleCostInr: number; terms: string; status: QuoteStatus;
}
export type SampleStatus = "requested" | "shipped" | "delivered" | "reviewed";
export interface SampleOrder {
  id: string; quoteId: string; address: string; trackingCode?: string;
  status: SampleStatus;
}
export const MILESTONE_ORDER = ["artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched"] as const;
export type Milestone = (typeof MILESTONE_ORDER)[number];
export type EscrowStatus = "none" | "funded" | "released" | "refunded";
export interface ProductionOrder {
  id: string; quoteId: string; designVersionHash: string;
  qty: number; escrowStatus: EscrowStatus;
  milestonesCompleted: Milestone[];
}