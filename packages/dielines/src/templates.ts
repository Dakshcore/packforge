// Original three templates (spec 5.2): STE, MAILER, RSC.
// v1.1: upward-flap polygons emitted CCW (erratum E2); mailer lid hinge sign
// corrected (erratum E1). See delivery notes.

import { pt, rect, round2, type Panel, type PanelGraph, type Vec2, type Crease, type PanelRole } from "./core.ts";

function bd(id: string, name: string, role: PanelRole, poly: Vec2[]): Panel {
  return { id, name, role, polygon: poly };
}

function cr(id: string, ax: number, ay: number, bx: number, by: number, fold: number, parent: string, child: string): Crease {
  return { id, a: pt(ax, ay), b: pt(bx, by), foldAngleDeg: fold, parentId: parent, childId: child };
}

export interface SteParams { L: number; W: number; H: number; boardThickness?: number; tuckDepth?: number; dustFlapDepth?: number; glueTabWidth?: number }

// Straight Tuck End carton. Defaults: tuck = W - t - 1, dust = min(0.75W, tuck-1).
export function straightTuckEnd(p: SteParams): PanelGraph {
  const t = p.boardThickness ?? 0.5;
  const g = p.glueTabWidth ?? 16;
  const tuck = round2(p.tuckDepth ?? (p.W - t - 1));
  const dust = round2(p.dustFlapDepth ?? Math.min(p.W * 0.75, tuck - 1));
  const { L, W, H } = p;
  const ch = 6, taper = 2, d = 3;
  const x1 = g, x2 = g + W, x3 = g + W + L, x4 = g + W + L + W, x5 = g + W + L + W + L;
  const panels: Panel[] = [
    bd("glue-tab", "Glue tab", "glue-tab", [pt(x1, 0), pt(x1, H), pt(0, H - ch), pt(0, ch)]),
    bd("side-left", "Side panel (left)", "body", rect(x1, 0, x2, H)),
    bd("front", "Front panel", "body", rect(x2, 0, x3, H)),
    bd("side-right", "Side panel (right)", "body", rect(x3, 0, x4, H)),
    bd("back", "Back panel", "body", rect(x4, 0, x5, H)),
    bd("tuck-top-front", "Top tuck (front)", "tuck-flap", [pt(x2, H), pt(x3, H), pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck)]),
    bd("tuck-top-back", "Top tuck (back)", "tuck-flap", [pt(x4, H), pt(x5, H), pt(x5 - taper, H + tuck), pt(x4 + taper, H + tuck)]),
    bd("dust-top-left", "Dust flap (top left)", "dust-flap", [pt(x1, H), pt(x2, H), pt(x2 - d, H + dust), pt(x1 + d, H + dust)]),
    bd("dust-top-right", "Dust flap (top right)", "dust-flap", [pt(x3, H), pt(x4, H), pt(x4 - d, H + dust), pt(x3 + d, H + dust)]),
    bd("tuck-bottom-front", "Bottom tuck (front)", "tuck-flap", [pt(x2, 0), pt(x2 + taper, -tuck), pt(x3 - taper, -tuck), pt(x3, 0)]),
    bd("tuck-bottom-back", "Bottom tuck (back)", "tuck-flap", [pt(x4, 0), pt(x4 + taper, -tuck), pt(x5 - taper, -tuck), pt(x5, 0)]),
    bd("dust-bottom-left", "Dust flap (bottom left)", "dust-flap", [pt(x1, 0), pt(x1 + d, -dust), pt(x2 - d, -dust), pt(x2, 0)]),
    bd("dust-bottom-right", "Dust flap (bottom right)", "dust-flap", [pt(x3, 0), pt(x3 + d, -dust), pt(x4 - d, -dust), pt(x4, 0)]),
  ];
  const creases: Crease[] = [
    cr("hinge-glue", x1, 0, x1, H, -90, "side-left", "glue-tab"),
    cr("v-front", x2, 0, x2, H, 90, "side-left", "front"),
    cr("v-right", x3, 0, x3, H, 90, "front", "side-right"),
    cr("v-back", x4, 0, x4, H, 90, "side-right", "back"),
    cr("h-tuck-top-front", x2, H, x3, H, -90, "front", "tuck-top-front"),
    cr("h-tuck-top-back", x4, H, x5, H, -90, "back", "tuck-top-back"),
    cr("h-dust-top-left", x1, H, x2, H, -90, "side-left", "dust-top-left"),
    cr("h-dust-top-right", x3, H, x4, H, -90, "side-right", "dust-top-right"),
    cr("h-tuck-bot-front", x2, 0, x3, 0, 90, "front", "tuck-bottom-front"),
    cr("h-tuck-bot-back", x4, 0, x5, 0, 90, "back", "tuck-bottom-back"),
    cr("h-dust-bot-left", x1, 0, x2, 0, 90, "side-left", "dust-bottom-left"),
    cr("h-dust-bot-right", x3, 0, x4, 0, 90, "side-right", "dust-bottom-right"),
  ];
  const spans: Array<[number, number, number, number]> = [[x1, x2, dust, d], [x2, x3, tuck, taper], [x3, x4, dust, d], [x4, x5, tuck, taper]];
  const loop: Vec2[] = [pt(0, ch), pt(x1, 0)];
  for (const [xa, xb, dd, ins] of spans) loop.push(pt(xa + ins, -dd), pt(xb - ins, -dd), pt(xb, 0));
  loop.push(pt(x5, H));
  for (let i = spans.length - 1; i >= 0; i--) {
    const [xa, xb, dd, ins] = spans[i] as [number, number, number, number];
    loop.push(pt(xb - ins, H + dd), pt(xa + ins, H + dd), pt(xa, H));
  }
  loop.push(pt(0, H - ch));
  return {
    templateCode: "STE", templateVersion: "ste-1",
    params: { L, W, H, boardThickness: t, tuckDepth: tuck, dustFlapDepth: dust, glueTabWidth: g },
    units: "mm", sheet: { minX: 0, minY: -tuck, maxX: x5, maxY: H + tuck },
    panels, creases, cutLoops: [loop], gluePanels: ["glue-tab"], grainHint: "vertical",
  };
}

export interface MailerParams { L: number; W: number; H: number; tuckFraction?: number; lidClearance?: number }

// Roll-end tuck-top mailer. Lid = W + clearance; tuck = tuckFraction * H.
export function mailerBox(p: MailerParams): PanelGraph {
  const { L, W, H } = p;
  const lid = round2(W + (p.lidClearance ?? 2));
  const tuck = round2(H * (p.tuckFraction ?? 0.6));
  const T = round2(W + H + lid + tuck);
  const panels: Panel[] = [
    bd("front-wall", "Front wall", "body", rect(0, -H, L, 0)),
    bd("base", "Base", "base", rect(0, 0, L, W)),
    bd("rear-wall", "Rear wall", "body", rect(0, W, L, W + H)),
    bd("lid", "Lid", "lid", rect(0, W + H, L, W + H + lid)),
    bd("tuck-flap", "Tuck flap", "tuck-flap", rect(0, W + H + lid, L, T)),
    bd("wing-left", "Side wing (left)", "wing", rect(-H, 0, 0, W)),
    bd("wing-right", "Side wing (right)", "wing", rect(L, 0, L + H, W)),
  ];
  const creases: Crease[] = [
    cr("h-base-front", 0, 0, L, 0, -90, "base", "front-wall"),
    cr("h-base-rear", 0, W, L, W, 90, "base", "rear-wall"),
    cr("h-rear-lid", 0, W + H, L, W + H, 90, "rear-wall", "lid"),
    cr("h-lid-tuck", 0, W + H + lid, L, W + H + lid, 90, "lid", "tuck-flap"),
    cr("v-wing-left", 0, 0, 0, W, 90, "base", "wing-left"),
    cr("v-wing-right", L, 0, L, W, -90, "base", "wing-right"),
  ];
  const loop: Vec2[] = [pt(-H, 0), pt(0, 0), pt(0, -H), pt(L, -H), pt(L, 0), pt(L + H, 0), pt(L + H, W), pt(L, W), pt(L, W + H), pt(L, T), pt(0, T), pt(0, W + H), pt(0, W), pt(-H, W)];
  return {
    templateCode: "MAILER", templateVersion: "mailer-1",
    params: { L, W, H, lidDepth: lid, tuckDepth: tuck },
    units: "mm", sheet: { minX: -H, minY: -H, maxX: L + H, maxY: T },
    panels, creases, cutLoops: [loop], gluePanels: [], grainHint: "horizontal",
  };
}

export interface RscParams { L: number; W: number; H: number; jointWidth?: number; flapDepth?: number }

// Regular Slotted Container. All flaps = W/2 (outer flaps meet at centre).
export function rscShipper(p: RscParams): PanelGraph {
  const { L, W, H } = p;
  const J = p.jointWidth ?? 35;
  const F = round2(p.flapDepth ?? W / 2);
  const ch = 6;
  const xs = [J, J + W, J + W + L, J + W + L + W, J + W + L + W + L];
  const ids = ["p1", "p2", "p3", "p4"];
  const panels: Panel[] = [
    bd("joint-tab", "Manufacturer joint", "joint-tab", [pt(xs[0] as number, 0), pt(xs[0] as number, H), pt(0, H - ch), pt(0, ch)]),
  ];
  for (let i = 0; i < 4; i++) {
    const xa = xs[i] as number, xb = xs[i + 1] as number;
    panels.push(bd(ids[i] as string, "Body panel " + (i + 1), "body", rect(xa, 0, xb, H)));
    panels.push(bd("flap-top-" + ids[i], "Top flap " + (i + 1), "top-flap", rect(xa, H, xb, H + F)));
    panels.push(bd("flap-bot-" + ids[i], "Bottom flap " + (i + 1), "bottom-flap", rect(xa, -F, xb, 0)));
  }
  const creases: Crease[] = [
    cr("hinge-joint", xs[0] as number, 0, xs[0] as number, H, -90, "p1", "joint-tab"),
    cr("v1", xs[1] as number, 0, xs[1] as number, H, 90, "p1", "p2"),
    cr("v2", xs[2] as number, 0, xs[2] as number, H, 90, "p2", "p3"),
    cr("v3", xs[3] as number, 0, xs[3] as number, H, 90, "p3", "p4"),
  ];
  for (let i = 0; i < 4; i++) {
    const xa = xs[i] as number, xb = xs[i + 1] as number;
    creases.push(cr("h-top-" + ids[i], xa, H, xb, H, -90, ids[i] as string, "flap-top-" + ids[i]));
    creases.push(cr("h-bot-" + ids[i], xa, 0, xb, 0, 90, ids[i] as string, "flap-bot-" + ids[i]));
  }
  const spans: Array<[number, number]> = [[xs[0] as number, xs[1] as number], [xs[1] as number, xs[2] as number], [xs[2] as number, xs[3] as number], [xs[3] as number, xs[4] as number]];
  const loop: Vec2[] = [pt(0, ch), pt(xs[0] as number, 0)];
  for (const [xa, xb] of spans) loop.push(pt(xa, -F), pt(xb, -F), pt(xb, 0));
  loop.push(pt(xs[4] as number, H));
  for (let i = 3; i >= 0; i--) {
    const [xa, xb] = spans[i] as [number, number];
    loop.push(pt(xb, H + F), pt(xa, H + F), pt(xa, H));
  }
  loop.push(pt(0, H - ch));
  return {
    templateCode: "RSC", templateVersion: "rsc-1",
    params: { L, W, H, jointWidth: J, flapDepth: F },
    units: "mm", sheet: { minX: 0, minY: -F, maxX: xs[4] as number, maxY: H + F },
    panels, creases, cutLoops: [loop], gluePanels: ["joint-tab"], grainHint: "vertical",
  };
}
