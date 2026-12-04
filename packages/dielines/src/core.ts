// PackForge parametric dieline core (Law #1: deterministic math, never AI).
// Millimetres, y-up, sheet origin bottom-left; all coords rounded to 0.01 mm.

export interface Vec2 { x: number; y: number }

export interface Crease {
  id: string;
  a: Vec2; b: Vec2;            // hinge; axis direction is a -> b
  foldAngleDeg: number;        // signed fold at 100 percent (right-hand about a->b)
  parentId: string; childId: string;
}

export type PanelRole = "body" | "top-flap" | "bottom-flap" | "dust-flap" | "tuck-flap" | "glue-tab" | "joint-tab" | "lid" | "base" | "wing";

export interface Panel { id: string; name: string; role: PanelRole; polygon: Vec2[] }

export interface Bounds { minX: number; minY: number; maxX: number; maxY: number }

export interface PanelGraph {
  templateCode: string;
  templateVersion: string;
  params: Record<string, number>;
  units: "mm";
  sheet: Bounds;
  panels: Panel[];
  creases: Crease[];
  cutLoops: Vec2[][];
  gluePanels: string[];
  grainHint: "vertical" | "horizontal";
}

export interface ValidationIssue { rule: string; severity: "error" | "warning"; message: string }

export interface DielineInstance { graph: PanelGraph; issues: ValidationIssue[] }

export function round2(v: number): number { return Math.floor(v * 100 + 0.5) / 100; }
export function pt(x: number, y: number): Vec2 { return { x: round2(x), y: round2(y) }; }
export function rect(x0: number, y0: number, x1: number, y1: number): Vec2[] {
  return [pt(x0, y0), pt(x1, y0), pt(x1, y1), pt(x0, y1)];
}

export function bboxOf(pts: Vec2[]): Bounds {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const p of pts) {
    if (p.x < minX) minX = p.x; if (p.y < minY) minY = p.y;
    if (p.x > maxX) maxX = p.x; if (p.y > maxY) maxY = p.y;
  }
  return { minX, minY, maxX, maxY };
}

export function sheetBounds(g: PanelGraph): Bounds {
  const all: Vec2[] = [];
  for (const loop of g.cutLoops) for (const p of loop) all.push(p);
  return bboxOf(all);
}

export function polygonArea(pts: Vec2[]): number {
  let a = 0;
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i] as Vec2, q = pts[(i + 1) % pts.length] as Vec2;
    a += p.x * q.y - q.x * p.y;
  }
  return a / 2;
}

// Deterministic clearance / validity checks per template family.
export function validateGraph(g: PanelGraph): ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  for (const p of g.panels) {
    if (!(polygonArea(p.polygon) > 0)) {
      issues.push({ rule: "POLYGON_WINDING", severity: "error", message: "Panel " + p.id + " is not CCW" });
    }
  }
  const sb = sheetBounds(g);
  if (!isFinite(sb.minX) || sb.maxX - sb.minX <= 0) {
    issues.push({ rule: "SHEET_EMPTY", severity: "error", message: "Empty cut geometry" });
  }
  // Every builder stamps its full parameter set on the graph. A missing value
  // would turn a check into NaN > x (always false) and hide the issue, so fail.
  const P = (k: string): number => {
    const v = g.params[k];
    if (typeof v !== "number" || !isFinite(v)) throw new Error(g.templateCode + " graph is missing param " + k);
    return v;
  };
  const carton = g.templateCode === "STE" || g.templateCode === "RTE" || g.templateCode === "AUTO_BOTTOM";
  if (carton) {
    if (P("tuckDepth") + P("boardThickness") > P("W")) issues.push({ rule: "TUCK_CLEARANCE", severity: "error", message: "Tuck flap does not fit inside W" });
    if (P("dustFlapDepth") > P("tuckDepth") - 1) issues.push({ rule: "DUST_CLEARANCE", severity: "warning", message: "Dust flaps may bind against tuck flap" });
    if (P("glueTabWidth") < 15) issues.push({ rule: "MIN_GLUE_TAB", severity: "error", message: "Glue tab below 15 mm minimum" });
    if (P("H") > 3 * P("L")) issues.push({ rule: "ASPECT", severity: "warning", message: "Very tall carton: check grain and filling-line stability" });
  }
  if (g.templateCode === "MAILER") {
    if (P("lidDepth") < P("W")) issues.push({ rule: "LID_COVERAGE", severity: "error", message: "Lid does not cover base depth" });
    if (P("tuckDepth") > 0.8 * P("H")) issues.push({ rule: "TUCK_DEPTH", severity: "warning", message: "Tuck flap deeper than 0.8H may bow open" });
  }
  if (g.templateCode === "RSC") {
    if (P("flapDepth") * 2 > Math.max(P("L"), P("W")) + 0.01) issues.push({ rule: "FLAP_OVERLAP", severity: "warning", message: "Outer flaps overlap beyond centre" });
    if (P("W") > P("L")) issues.push({ rule: "ASPECT", severity: "warning", message: "W > L: swap dimensions so outer flaps meet at centre" });
    if (P("jointWidth") < 15) issues.push({ rule: "MIN_JOINT", severity: "error", message: "Manufacturer joint below 15 mm" });
  }
  if (g.templateCode === "TRAY" && P("H") > Math.min(P("L"), P("W"))) {
    issues.push({ rule: "WALL_BOW", severity: "warning", message: "Walls taller than the smallest footprint side may bow" });
  }
  if (g.templateCode === "TWO_PIECE" && P("lidWallHeight") < 0.35 * P("H")) {
    issues.push({ rule: "LID_SLIP", severity: "warning", message: "Lid wall below 35 percent of base wall: lid may slip off" });
  }
  if ((g.templateCode === "SLEEVE" || g.templateCode === "LABEL") && P("overlap") < 15) {
    issues.push({ rule: "MIN_LAP", severity: "error", message: "Glue lap below 15 mm minimum" });
  }
  if (g.templateCode === "POUCH" && (P("sealBand") < 8 || P("sealBand") > 15)) {
    issues.push({ rule: "SEAL_BAND", severity: "warning", message: "Seal band outside the typical 8-15 mm range" });
  }
  return issues;
}
