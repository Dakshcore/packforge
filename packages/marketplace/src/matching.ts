// Match engine (spec 5.11): capability fit + geo proximity + rating, with a
// plain-language explanation. Portable haversine here; the API layer uses
// PostGIS for indexed radius queries - same formula, indexed.
import type { Factory, PrintProcess } from "./types.ts";

export interface MatchRequest {
  process: PrintProcess;
  substrate: string;
  sheetW: number; sheetH: number; // required sheet size (mm)
  qty: number;
  finishes: string[];
  certificationsRequired: string[];
  dielineFamily: string;
  near?: { lat: number; lng: number; radiusKm: number };
}
export interface MatchResult {
  factory: Factory;
  score: number; // 0..1
  eligible: boolean;
  reasons: string[];
  disqualifications: string[];
}
export function haversineKm(a: { lat: number; lng: number }, b: { lat: number; lng: number }): number {
  const R = 6371;
  const dLat = ((b.lat - a.lat) * Math.PI) / 180;
  const dLng = ((b.lng - a.lng) * Math.PI) / 180;
  const s = Math.sin(dLat / 2) ** 2 + Math.cos((a.lat * Math.PI) / 180) * Math.cos((b.lat * Math.PI) / 180) * Math.sin(dLng / 2) ** 2;
  return Math.round(2 * R * Math.asin(Math.sqrt(s)));
}
export function matchFactories(req: MatchRequest, factories: Factory[]): MatchResult[] {
  const out: MatchResult[] = [];
  for (const f of factories) {
    const dis: string[] = [];
    const reasons: string[] = [];
    if (f.status !== "verified") dis.push("not verified");
    const hasProc = f.processes.includes(req.process);
    if (hasProc) reasons.push(req.process + " press"); else dis.push("no " + req.process + " press");
    const hasSub = f.substrates.includes(req.substrate);
    if (hasSub) reasons.push(req.substrate + " stock"); else dis.push("no " + req.substrate);
    const fitsSheet = f.maxSheetSizeMm.w >= req.sheetW && f.maxSheetSizeMm.h >= req.sheetH;
    if (fitsSheet) reasons.push("sheet " + f.maxSheetSizeMm.w + "x" + f.maxSheetSizeMm.h); else dis.push("sheet too small");
    const meetsQty = req.qty >= f.minQty;
    if (meetsQty) reasons.push("MOQ " + f.minQty); else dis.push("below MOQ " + f.minQty);
    const missingCert = req.certificationsRequired.filter(c => !f.certifications.includes(c));
    const hasCerts = missingCert.length === 0;
    if (!hasCerts) dis.push("missing certs: " + missingCert.join(","));
    const finishHits = req.finishes.filter(x => f.finishes.includes(x));
    if (finishHits.length > 0) reasons.push("in-house " + finishHits.join("+"));
    const hasFamily = f.dielineFamilies.includes(req.dielineFamily);
    if (!hasFamily) dis.push("no " + req.dielineFamily + " experience");
    // Capability fit: six hard checks plus the share of requested finishes done in-house.
    const finishFit = req.finishes.length === 0 ? 1 : finishHits.length / req.finishes.length;
    const capHits = [hasProc, hasSub, fitsSheet, meetsQty, hasCerts, hasFamily].filter(Boolean).length + finishFit;
    const capDen = 7;
    const capFit = Math.min(1, capHits / capDen);
    let geoFit = 0.5;
    if (req.near) {
      const d = haversineKm(req.near, f.location);
      geoFit = Math.max(0, 1 - d / req.near.radiusKm);
      reasons.push(d + "km from your location");
    }
    const ratingFit = f.rating / 5;
    const score = Math.round((capFit * 0.6 + geoFit * 0.25 + ratingFit * 0.15) * 1000) / 1000;
    out.push({ factory: f, score, eligible: dis.length === 0, reasons, disqualifications: dis });
  }
  out.sort((a, b) => b.score - a.score);
  return out;
}

export function explainMatch(m: MatchResult): string {
  if (m.disqualifications.length > 0) return m.factory.legalName + ": not eligible - " + m.disqualifications.join(", ");
  return "Matched: " + m.reasons.join(", ") + " (score " + m.score + ")";
}