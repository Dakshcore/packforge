import type { VesselParams } from "./grammar.ts";
import { MATERIAL_PROCESS } from "./grammar.ts";
import { matchNeck } from "./necks.ts";
import { bodyRadius, totalHeightMm } from "./profile.ts";
export interface Issue { rule: string; severity: "error" | "warning" | "info"; message: string }
// Effective draft angle (degrees) of the body wall vs the pull direction.
export function draftAngleDeg(p: VesselParams): number {
  const rBase = bodyRadius(p, 0);
  const rTop = bodyRadius(p, 1);
  return (Math.atan2(rTop - rBase, p.bodyHeightMm) * 180) / Math.PI;
}
export function validateVessel(p: VesselParams): Issue[] {
  const out: Issue[] = [];
  const route = MATERIAL_PROCESS[p.material].process;
  const plastic = route === "injection" || route === "blow-mold";
  // DRAFT: plastics need >= 1.5 deg for clean ejection; glass blow molds tolerate near-zero.
  if (plastic && draftAngleDeg(p) < 1.5) {
    out.push({ rule: "DRAFT_ANGLE", severity: "error", message: "Body draft " + draftAngleDeg(p).toFixed(2) + " deg < 1.5 deg minimum for " + route + " ejection" });
  }
  // UNDERCUT: hourglass waist vs straight pull.
  if (p.body.style === "hourglass") {
    out.push({ rule: "UNDERCUT_BODY", severity: "warning", message: "Hourglass silhouette needs a two-part or collapsible core; confirm tooling budget" });
  }
  // NECK STANDARD: non-standard finishes mean custom tooling cost.
  const std = matchNeck(p.neck.outerDiameterMm, p.neck.heightMm);
  if (!std) {
    out.push({ rule: "NECK_NONSTANDARD", severity: "warning", message: "Neck " + p.neck.outerDiameterMm + "/" + p.neck.heightMm + " not in GPI table - custom mould + custom closure" });
  }
  // SINK: thick plastic sections sink as they cool.
  if (plastic && p.wallThicknessMm > 4) {
    out.push({ rule: "SINK_RISK", severity: "warning", message: "Wall " + p.wallThicknessMm + " mm prone to sink marks on " + route });
  }
  // MIN WALL by material family.
  const minWall = p.material.startsWith("glass") ? 1.0 : 0.8;
  if (p.wallThicknessMm < minWall) {
    out.push({ rule: "MIN_WALL", severity: "error", message: "Wall " + p.wallThicknessMm + " mm below " + minWall + " mm for " + p.material });
  }
  // STABILITY: tall slim vessels tip on shelf.
  const aspect = totalHeightMm(p) / p.body.diameterMm;
  if (aspect > 6) {
    out.push({ rule: "TIP_OVER", severity: "warning", message: "Height/diameter " + aspect.toFixed(1) + " - shelf stability risk, consider wider base or footed base" });
  }
  // BASE: deep concavity hurts standing stability.
  if (p.base.style === "concave" && (p.base.concavityMm ?? 0) > 0.15 * p.body.diameterMm) {
    out.push({ rule: "BASE_STABILITY", severity: "warning", message: "Concavity exceeds 15% of diameter - rocking risk" });
  }
  return out;
}
