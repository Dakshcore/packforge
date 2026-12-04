// Remaining seven parametric templates (spec 5.2): RTE, AUTO_BOTTOM, TRAY,
// TWO_PIECE, SLEEVE, POUCH, LABEL. Same laws as templates.ts: pure functions
// (params) => PanelGraph, mm, y-up, 0.01mm rounding, CCW panel polygons.

import { pt, rect, round2, type Panel, type PanelGraph, type Vec2, type Crease, type PanelRole } from "./core.ts";

function bd(id: string, name: string, role: PanelRole, poly: Vec2[]): Panel {
  return { id, name, role, polygon: poly };
}

function cr(id: string, ax: number, ay: number, bx: number, by: number, fold: number, parent: string, child: string): Crease {
  return { id, a: pt(ax, ay), b: pt(bx, by), foldAngleDeg: fold, parentId: parent, childId: child };
}

function cartonCols(g: number, L: number, W: number): [number, number, number, number, number] {
  return [g, g + W, g + W + L, g + W + L + W, g + W + L + W + L];
}

export interface RteParams { L: number; W: number; H: number; boardThickness?: number; tuckDepth?: number; dustFlapDepth?: number; glueTabWidth?: number }

// Reverse Tuck End: top tuck hinges from the FRONT panel, bottom tuck from the
// BACK panel (opposite of STE) so one end can be sealed shut. Dust flaps on
// both side panels at each end; front-bottom and back-top edges stay flat.
export function reverseTuckEnd(p: RteParams): PanelGraph {
  const t = p.boardThickness ?? 0.5;
  const g = p.glueTabWidth ?? 16;
  const tuck = round2(p.tuckDepth ?? (p.W - t - 1));
  const dust = round2(p.dustFlapDepth ?? Math.min(p.W * 0.75, tuck - 1));
  const { L, W, H } = p;
  const ch = 6, taper = 2, d = 3;
  const [x1, x2, x3, x4, x5] = cartonCols(g, L, W);
  const panels: Panel[] = [
    bd("glue-tab", "Glue tab", "glue-tab", [pt(x1, 0), pt(x1, H), pt(0, H - ch), pt(0, ch)]),
    bd("side-left", "Side panel (left)", "body", rect(x1, 0, x2, H)),
    bd("front", "Front panel", "body", rect(x2, 0, x3, H)),
    bd("side-right", "Side panel (right)", "body", rect(x3, 0, x4, H)),
    bd("back", "Back panel", "body", rect(x4, 0, x5, H)),
    bd("dust-top-left", "Dust flap (top left)", "dust-flap", [pt(x1, H), pt(x2, H), pt(x2 - d, H + dust), pt(x1 + d, H + dust)]),
    bd("tuck-top-front", "Top tuck (front)", "tuck-flap", [pt(x2, H), pt(x3, H), pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck)]),
    bd("dust-top-right", "Dust flap (top right)", "dust-flap", [pt(x3, H), pt(x4, H), pt(x4 - d, H + dust), pt(x3 + d, H + dust)]),
    bd("tuck-bottom-back", "Bottom tuck (back)", "tuck-flap", [pt(x4, 0), pt(x4 + taper, -tuck), pt(x5 - taper, -tuck), pt(x5, 0)]),
    bd("dust-bottom-right", "Dust flap (bottom right)", "dust-flap", [pt(x3, 0), pt(x3 + d, -dust), pt(x4 - d, -dust), pt(x4, 0)]),
    bd("dust-bottom-left", "Dust flap (bottom left)", "dust-flap", [pt(x1, 0), pt(x1 + d, -dust), pt(x2 - d, -dust), pt(x2, 0)]),
  ];
  const creases: Crease[] = [
    cr("hinge-glue", x1, 0, x1, H, -90, "side-left", "glue-tab"),
    cr("v-front", x2, 0, x2, H, 90, "side-left", "front"),
    cr("v-right", x3, 0, x3, H, 90, "front", "side-right"),
    cr("v-back", x4, 0, x4, H, 90, "side-right", "back"),
    cr("h-dust-top-left", x1, H, x2, H, -90, "side-left", "dust-top-left"),
    cr("h-tuck-top-front", x2, H, x3, H, -90, "front", "tuck-top-front"),
    cr("h-dust-top-right", x3, H, x4, H, -90, "side-right", "dust-top-right"),
    cr("h-tuck-bottom-back", x4, 0, x5, 0, 90, "back", "tuck-bottom-back"),
    cr("h-dust-bottom-right", x3, 0, x4, 0, 90, "side-right", "dust-bottom-right"),
    cr("h-dust-bottom-left", x1, 0, x2, 0, 90, "side-left", "dust-bottom-left"),
  ];
  const loop: Vec2[] = [pt(0, ch), pt(x1, 0)];
  loop.push(pt(x1 + d, -dust), pt(x2 - d, -dust), pt(x2, 0));
  loop.push(pt(x3, 0));
  loop.push(pt(x3 + d, -dust), pt(x4 - d, -dust), pt(x4, 0));
  loop.push(pt(x4 + taper, -tuck), pt(x5 - taper, -tuck), pt(x5, 0));
  loop.push(pt(x5, H), pt(x4, H));
  loop.push(pt(x4 - d, H + dust), pt(x3 + d, H + dust), pt(x3, H));
  loop.push(pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck), pt(x2, H));
  loop.push(pt(x2 - d, H + dust), pt(x1 + d, H + dust), pt(x1, H));
  loop.push(pt(0, H - ch));
  return {
    templateCode: "RTE", templateVersion: "rte-1",
    params: { L, W, H, boardThickness: t, tuckDepth: tuck, dustFlapDepth: dust, glueTabWidth: g },
    units: "mm", sheet: { minX: 0, minY: -tuck, maxX: x5, maxY: H + tuck },
    panels, creases, cutLoops: [loop], gluePanels: ["glue-tab"], grainHint: "vertical",
  };
}

export interface AutoBottomParams { L: number; W: number; H: number; boardThickness?: number; tuckDepth?: number; dustFlapDepth?: number; glueTabWidth?: number }

// Auto-bottom (crash-lock) carton, v1 hinge model: two half-depth major flaps
// meet at centre; two tapered glue wings bond to them. Crash-lock diagonal
// creases are drawn as VAL marks in Phase 3 (DECISIONS D14). Top closure as RTE.
export function autoBottom(p: AutoBottomParams): PanelGraph {
  const t = p.boardThickness ?? 0.5;
  const g = p.glueTabWidth ?? 16;
  const tuck = round2(p.tuckDepth ?? (p.W - t - 1));
  const dust = round2(p.dustFlapDepth ?? Math.min(p.W * 0.75, tuck - 1));
  const { L, W, H } = p;
  const ch = 6, taper = 2, d = 3, wi = 1.5;
  const [x1, x2, x3, x4, x5] = cartonCols(g, L, W);
  const hm = round2(W / 2);
  const hw = round2(W / 2 * 0.92);
  const panels: Panel[] = [
    bd("glue-tab", "Glue tab", "glue-tab", [pt(x1, 0), pt(x1, H), pt(0, H - ch), pt(0, ch)]),
    bd("side-left", "Side panel (left)", "body", rect(x1, 0, x2, H)),
    bd("front", "Front panel", "body", rect(x2, 0, x3, H)),
    bd("side-right", "Side panel (right)", "body", rect(x3, 0, x4, H)),
    bd("back", "Back panel", "body", rect(x4, 0, x5, H)),
    bd("dust-top-left", "Dust flap (top left)", "dust-flap", [pt(x1, H), pt(x2, H), pt(x2 - d, H + dust), pt(x1 + d, H + dust)]),
    bd("tuck-top-front", "Top tuck (front)", "tuck-flap", [pt(x2, H), pt(x3, H), pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck)]),
    bd("dust-top-right", "Dust flap (top right)", "dust-flap", [pt(x3, H), pt(x4, H), pt(x4 - d, H + dust), pt(x3 + d, H + dust)]),
    bd("major-front", "Auto-bottom major (front)", "bottom-flap", rect(x2, -hm, x3, 0)),
    bd("major-back", "Auto-bottom major (back)", "bottom-flap", rect(x4, -hm, x5, 0)),
    bd("wing-left", "Auto-bottom wing (left)", "glue-tab", [pt(x1, 0), pt(x1 + wi, -hw), pt(x2 - wi, -hw), pt(x2, 0)]),
    bd("wing-right", "Auto-bottom wing (right)", "glue-tab", [pt(x3, 0), pt(x3 + wi, -hw), pt(x4 - wi, -hw), pt(x4, 0)]),
  ];
  const creases: Crease[] = [
    cr("hinge-glue", x1, 0, x1, H, -90, "side-left", "glue-tab"),
    cr("v-front", x2, 0, x2, H, 90, "side-left", "front"),
    cr("v-right", x3, 0, x3, H, 90, "front", "side-right"),
    cr("v-back", x4, 0, x4, H, 90, "side-right", "back"),
    cr("h-dust-top-left", x1, H, x2, H, -90, "side-left", "dust-top-left"),
    cr("h-tuck-top-front", x2, H, x3, H, -90, "front", "tuck-top-front"),
    cr("h-dust-top-right", x3, H, x4, H, -90, "side-right", "dust-top-right"),
    cr("h-major-front", x2, 0, x3, 0, 90, "front", "major-front"),
    cr("h-major-back", x4, 0, x5, 0, 90, "back", "major-back"),
    cr("h-wing-left", x1, 0, x2, 0, 90, "side-left", "wing-left"),
    cr("h-wing-right", x3, 0, x4, 0, 90, "side-right", "wing-right"),
  ];
  const loop: Vec2[] = [pt(0, ch), pt(x1, 0)];
  loop.push(pt(x1 + wi, -hw), pt(x2 - wi, -hw), pt(x2, 0));
  loop.push(pt(x2, -hm), pt(x3, -hm), pt(x3, 0));
  loop.push(pt(x3 + wi, -hw), pt(x4 - wi, -hw), pt(x4, 0));
  loop.push(pt(x4, -hm), pt(x5, -hm), pt(x5, 0));
  loop.push(pt(x5, H), pt(x4, H));
  loop.push(pt(x4 - d, H + dust), pt(x3 + d, H + dust), pt(x3, H));
  loop.push(pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck), pt(x2, H));
  loop.push(pt(x2 - d, H + dust), pt(x1 + d, H + dust), pt(x1, H));
  loop.push(pt(0, H - ch));
  return {
    templateCode: "AUTO_BOTTOM", templateVersion: "autobottom-1",
    params: { L, W, H, boardThickness: t, tuckDepth: tuck, dustFlapDepth: dust, glueTabWidth: g },
    units: "mm", sheet: { minX: 0, minY: -hm, maxX: x5, maxY: H + tuck },
    panels, creases, cutLoops: [loop], gluePanels: ["glue-tab", "wing-left", "wing-right"], grainHint: "vertical",
  };
}

export interface TrayParams { L: number; W: number; H: number }

// Half-slotted tray (HST): base + four walls, mitred corners (shared corner
// edges, no corner tabs in v1).
export function halfSlottedTray(p: TrayParams): PanelGraph {
  const { L, W, H } = p;
  const panels: Panel[] = [
    bd("base", "Base", "base", rect(0, 0, L, W)),
    bd("wall-front", "Front wall", "body", rect(0, -H, L, 0)),
    bd("wall-back", "Back wall", "body", rect(0, W, L, W + H)),
    bd("wall-left", "Left wall", "body", rect(-H, 0, 0, W)),
    bd("wall-right", "Right wall", "body", rect(L, 0, L + H, W)),
  ];
  const creases: Crease[] = [
    cr("h-front", 0, 0, L, 0, -90, "base", "wall-front"),
    cr("h-back", 0, W, L, W, 90, "base", "wall-back"),
    cr("h-left", 0, 0, 0, W, 90, "base", "wall-left"),
    cr("h-right", L, 0, L, W, -90, "base", "wall-right"),
  ];
  const loop: Vec2[] = [pt(0, -H), pt(L, -H), pt(L, 0), pt(L + H, 0), pt(L + H, W), pt(L, W), pt(L, W + H), pt(0, W + H), pt(0, W), pt(-H, W), pt(-H, 0), pt(0, 0)];
  return {
    templateCode: "TRAY", templateVersion: "tray-1",
    params: { L, W, H },
    units: "mm", sheet: { minX: -H, minY: -H, maxX: L + H, maxY: W + H },
    panels, creases, cutLoops: [loop], gluePanels: [], grainHint: "vertical",
  };
}

export interface TwoPieceParams { L: number; W: number; H: number; lidWallFraction?: number; clearance?: number }

// Two-piece rigid (base + lid): two independent tray trees on one sheet.
// Lid walls wrap outside the base walls; clearance c grows the lid footprint.
export function twoPiece(p: TwoPieceParams): PanelGraph {
  const { L, W, H } = p;
  const c = p.clearance ?? 1.5;
  const hl = round2(H * (p.lidWallFraction ?? 0.55));
  const L2 = round2(L + 2 * c), W2 = round2(W + 2 * c);
  const gx = round2(L + H + 20);
  const panels: Panel[] = [
    bd("base", "Base", "base", rect(0, 0, L, W)),
    bd("b-front", "Base front wall", "body", rect(0, -H, L, 0)),
    bd("b-back", "Base back wall", "body", rect(0, W, L, W + H)),
    bd("b-left", "Base left wall", "body", rect(-H, 0, 0, W)),
    bd("b-right", "Base right wall", "body", rect(L, 0, L + H, W)),
    bd("lid", "Lid top", "lid", rect(gx, 0, gx + L2, W2)),
    bd("l-front", "Lid front wall", "body", rect(gx, -hl, gx + L2, 0)),
    bd("l-back", "Lid back wall", "body", rect(gx, W2, gx + L2, W2 + hl)),
    bd("l-left", "Lid left wall", "body", rect(gx - hl, 0, gx, W2)),
    bd("l-right", "Lid right wall", "body", rect(gx + L2, 0, gx + L2 + hl, W2)),
  ];
  const creases: Crease[] = [
    cr("bh-front", 0, 0, L, 0, -90, "base", "b-front"),
    cr("bh-back", 0, W, L, W, 90, "base", "b-back"),
    cr("bh-left", 0, 0, 0, W, 90, "base", "b-left"),
    cr("bh-right", L, 0, L, W, -90, "base", "b-right"),
    cr("lh-front", gx, 0, gx + L2, 0, -90, "lid", "l-front"),
    cr("lh-back", gx, W2, gx + L2, W2, 90, "lid", "l-back"),
    cr("lh-left", gx, 0, gx, W2, 90, "lid", "l-left"),
    cr("lh-right", gx + L2, 0, gx + L2, W2, -90, "lid", "l-right"),
  ];
  const lb: Vec2[] = [pt(0, -H), pt(L, -H), pt(L, 0), pt(L + H, 0), pt(L + H, W), pt(L, W), pt(L, W + H), pt(0, W + H), pt(0, W), pt(-H, W), pt(-H, 0), pt(0, 0)];
  const ll: Vec2[] = [pt(gx, -hl), pt(gx + L2, -hl), pt(gx + L2, 0), pt(gx + L2 + hl, 0), pt(gx + L2 + hl, W2), pt(gx + L2, W2), pt(gx + L2, W2 + hl), pt(gx, W2 + hl), pt(gx, W2), pt(gx - hl, W2), pt(gx - hl, 0), pt(gx, 0)];
  return {
    templateCode: "TWO_PIECE", templateVersion: "twopiece-1",
    params: { L, W, H, lidWallHeight: hl, clearance: c },
    units: "mm",
    sheet: { minX: -H, minY: -Math.max(H, hl), maxX: gx + L2 + hl, maxY: Math.max(W + H, W2 + hl) },
    panels, creases, cutLoops: [lb, ll], gluePanels: [], grainHint: "vertical",
  };
}

export interface SleeveParams { L: number; W: number; bandHeight: number; overlap?: number }

// Sleeve / band: flat rectangle wrapping the box perimeter 2(L+W) plus glue
// lap; four vertical creases alternate fold direction around the box.
export function sleeve(p: SleeveParams): PanelGraph {
  const { L, W } = p;
  const Bh = p.bandHeight;
  const o = p.overlap ?? 18;
  const T = round2(o + W + L + W + L);
  const panels: Panel[] = [
    bd("lap", "Glue lap", "glue-tab", rect(0, 0, o, Bh)),
    bd("side-1", "Side panel 1", "body", rect(o, 0, o + W, Bh)),
    bd("front", "Front panel", "body", rect(o + W, 0, o + W + L, Bh)),
    bd("side-2", "Side panel 2", "body", rect(o + W + L, 0, o + W + L + W, Bh)),
    bd("back", "Back panel", "body", rect(o + W + L + W, 0, T, Bh)),
  ];
  const creases: Crease[] = [
    cr("c-lap", o, 0, o, Bh, -90, "side-1", "lap"),
    cr("c1", o + W, 0, o + W, Bh, 90, "side-1", "front"),
    cr("c2", o + W + L, 0, o + W + L, Bh, 90, "front", "side-2"),
    cr("c3", o + W + L + W, 0, o + W + L + W, Bh, 90, "side-2", "back"),
  ];
  const loop: Vec2[] = [pt(0, 2), pt(o, 0), pt(T, 0), pt(T, Bh), pt(o, Bh), pt(0, Bh - 2)];
  return {
    templateCode: "SLEEVE", templateVersion: "sleeve-1",
    params: { L, W, bandHeight: Bh, overlap: o },
    units: "mm", sheet: { minX: 0, minY: 0, maxX: T, maxY: Bh },
    panels, creases, cutLoops: [loop], gluePanels: ["lap"], grainHint: "horizontal",
  };
}

export interface PouchParams { width: number; height: number; sealBand?: number }

// Flat pouch (3-side-seal), v1 film model: front web + seal band + back web in
// one outline with side tear-notches. Seal edges are 180-degree creases so the
// fold viewer shows the pouch closing flat onto itself (DECISIONS D15).
export function flatPouch(p: PouchParams): PanelGraph {
  const W = p.width, H = p.height;
  const s = p.sealBand ?? 10;
  const TH = round2(2 * H + s);
  const n = 1.5, nh = 2;
  const mid = round2(H + s / 2);
  const panels: Panel[] = [
    bd("front", "Front web", "body", rect(0, 0, W, H)),
    bd("seal", "Bottom seal band", "joint-tab", rect(0, H, W, H + s)),
    bd("back", "Back web", "body", rect(0, H + s, W, TH)),
  ];
  const creases: Crease[] = [
    cr("seal-hinge", 0, H, W, H, 180, "front", "seal"),
    cr("back-hinge", 0, H + s, W, H + s, 180, "front", "back"),
  ];
  const loop: Vec2[] = [pt(0, 0), pt(W, 0), pt(W, mid - nh), pt(W - n, mid), pt(W, mid + nh), pt(W, TH), pt(0, TH), pt(0, mid + nh), pt(n, mid), pt(0, mid - nh)];
  return {
    templateCode: "POUCH", templateVersion: "pouch-1",
    params: { width: W, height: H, sealBand: s },
    units: "mm", sheet: { minX: 0, minY: 0, maxX: W, maxY: TH },
    panels, creases, cutLoops: [loop], gluePanels: [], grainHint: "vertical",
  };
}

export interface LabelParams { wrapWidth?: number; diameter?: number; height: number; overlap?: number }

// Wrap label: rectangle of width = circumference (pi*D or explicit) plus glue
// lap; single lap hinge.
export function wrapLabel(p: LabelParams): PanelGraph {
  const Cw = round2(p.wrapWidth ?? Math.PI * (p.diameter ?? 0));
  if (!(Cw > 0)) throw new Error("wrapLabel: provide wrapWidth or diameter");
  const Bh = p.height;
  const o = p.overlap ?? 15;
  const T = round2(Cw + o);
  const panels: Panel[] = [
    bd("body", "Label body", "body", rect(o, 0, T, Bh)),
    bd("lap", "Glue lap", "glue-tab", rect(0, 0, o, Bh)),
  ];
  const creases: Crease[] = [
    cr("lap-hinge", o, 0, o, Bh, -90, "body", "lap"),
  ];
  const loop: Vec2[] = [pt(0, 2), pt(o, 0), pt(T, 0), pt(T, Bh), pt(o, Bh), pt(0, Bh - 2)];
  return {
    templateCode: "LABEL", templateVersion: "label-1",
    params: { wrapWidth: Cw, height: Bh, overlap: o },
    units: "mm", sheet: { minX: 0, minY: 0, maxX: T, maxY: Bh },
    panels, creases, cutLoops: [loop], gluePanels: ["lap"], grainHint: "horizontal",
  };
}
