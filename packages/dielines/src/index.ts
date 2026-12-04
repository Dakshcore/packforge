// PackForge dieline library: 10 parametric templates, exporters, fold solver.

import { validateGraph, type DielineInstance, type PanelGraph, type ValidationIssue } from "./core.ts";
import { straightTuckEnd, mailerBox, rscShipper } from "./templates.ts";
import { reverseTuckEnd, autoBottom, halfSlottedTray, twoPiece, sleeve, flatPouch, wrapLabel } from "./templates2.ts";
import { fnv1a } from "./exporters.ts";

export * from "./core.ts";
export * from "./templates.ts";
export * from "./templates2.ts";
export * from "./exporters.ts";
export * from "./fold.ts";

export interface TemplateDef {
  code: string;
  family: string;
  name: string;
  build: (params: Record<string, number>) => PanelGraph;
  required: string[];
}

export const REGISTRY: Record<string, TemplateDef> = {
  STE: { code: "STE", family: "tuck-end", name: "Straight Tuck End", build: p => straightTuckEnd(p as never), required: ["L", "W", "H"] },
  RTE: { code: "RTE", family: "tuck-end", name: "Reverse Tuck End", build: p => reverseTuckEnd(p as never), required: ["L", "W", "H"] },
  AUTO_BOTTOM: { code: "AUTO_BOTTOM", family: "auto-bottom", name: "Auto-Bottom Box", build: p => autoBottom(p as never), required: ["L", "W", "H"] },
  MAILER: { code: "MAILER", family: "mailer", name: "Roll-End Tuck-Top Mailer", build: p => mailerBox(p as never), required: ["L", "W", "H"] },
  RSC: { code: "RSC", family: "shipper", name: "Regular Slotted Container", build: p => rscShipper(p as never), required: ["L", "W", "H"] },
  TRAY: { code: "TRAY", family: "tray", name: "Half-Slotted Tray", build: p => halfSlottedTray(p as never), required: ["L", "W", "H"] },
  TWO_PIECE: { code: "TWO_PIECE", family: "two-piece", name: "Two-Piece Rigid", build: p => twoPiece(p as never), required: ["L", "W", "H"] },
  SLEEVE: { code: "SLEEVE", family: "sleeve", name: "Sleeve / Band", build: p => sleeve(p as never), required: ["L", "W", "bandHeight"] },
  POUCH: { code: "POUCH", family: "pouch", name: "Flat Pouch", build: p => flatPouch(p as never), required: ["width", "height"] },
  LABEL: { code: "LABEL", family: "label", name: "Wrap Label", build: p => wrapLabel(p as never), required: ["height"] },
};

export function instantiate(code: string, params: Record<string, number>): DielineInstance {
  const def = REGISTRY[code];
  if (!def) throw new Error("Unknown dieline template: " + code);
  for (const r of def.required) {
    const v = params[r];
    if (typeof v !== "number" || !isFinite(v) || v <= 0) throw new Error("Param " + r + " must be a positive number");
  }
  if (code === "LABEL" && !((params.wrapWidth ?? 0) > 0) && !((params.diameter ?? 0) > 0)) {
    throw new Error("LABEL requires wrapWidth or diameter");
  }
  const graph = def.build(params);
  const issues: ValidationIssue[] = validateGraph(graph);
  return { graph, issues };
}

export function graphHash(g: PanelGraph): string {
  return fnv1a(JSON.stringify(g));
}
export * from "./cf2.ts";
