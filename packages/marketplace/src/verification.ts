// Supplier verification (spec 5.10). Format validation is deterministic and
// offline; LIVE GSTIN/Udyam lookups are network calls owned by the API layer
// (BLOCKERS B8) - a factory is only "verified" after admin document check.

import type { Factory, FactoryStatus } from "./types.ts";

// GSTIN: 2-digit state + 10-char PAN + entity code + Z + checksum.
export const GSTIN_RE = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$/;
// Udyam: UDYAM-XX-00-0000000 (state + district + serial).
export const UDYAM_RE = /^UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}$/;
export function validateRegistration(f: Pick<Factory, "gstin" | "udyamReg">): string[] {
  const errs: string[] = [];
  if (!GSTIN_RE.test(f.gstin)) errs.push("GSTIN format invalid (expected 15 chars: 2-digit state + PAN + entity + Z + checksum)");
  if (!UDYAM_RE.test(f.udyamReg)) errs.push("Udyam format invalid (expected UDYAM-XX-00-0000000)");
  return errs;
}

// Admin verification console action (spec 5.10). Refuses to verify while
// registrations are malformed; live-lookup confirmation is recorded separately.
export function adminVerify(f: Factory, adminId: string, docsChecked: boolean): Factory {
  if (!docsChecked) throw new Error("admin must complete document check first");
  const errs = validateRegistration(f);
  if (errs.length > 0) throw new Error("cannot verify: " + errs.join("; "));
  return { ...f, status: "verified" as FactoryStatus };
}