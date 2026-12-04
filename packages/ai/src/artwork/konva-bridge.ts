// Two-way bridge between panel artwork SVG (AI providers, dieline exporter)
// and Konva's node serialisation format ({ className, attrs, children }, the
// shape Konva.Node.create() accepts and node.toObject() emits). The editor
// renders these configs with react-konva; edits go back through konvaToSvg,
// so the DesignDocument keeps storing plain SVG (DECISIONS D66).
//
// Coordinates stay in the artwork's own user units (its viewBox). Element
// transforms are decomposed into Konva's x/y/rotation/scale/skew with the same
// maths Konva uses, so a dragged node's x()/y() is directly the new SVG
// position. Unsupported markup (defs, gradients, clip paths, styled text...) is
// carried as an opaque, non-rendering Group and written back byte-for-byte.
// Embedded data-URI images are kept as the untouched href string.

import { getAttr, parseXml, writeXml, type XmlElement, type XmlNode } from "./xml.ts";

export type KonvaClassName = "Group" | "Rect" | "Circle" | "Ellipse" | "Line" | "Path" | "Text" | "Image";

export interface SvgMeta {
  /** Source SVG tag (rect, circle, polygon, g, svg, ...). */
  tag: string;
  /** Attributes with no Konva equivalent, written back verbatim. */
  extra: Array<[string, string]>;
  /** Presentation properties set on the element itself (not inherited). */
  own: string[];
  /** Unsupported element, serialised verbatim. */
  raw?: string;
  /** Root only: markup before and after the <svg> element. */
  prolog?: string;
  epilog?: string;
  /** Root only: parsed viewBox [minX, minY, width, height]. */
  viewBox?: [number, number, number, number];
  /** Image only: which attribute carried the href. */
  hrefAttr?: string;
}

export interface KonvaAttrs {
  id?: string;
  x?: number; y?: number;
  rotation?: number; scaleX?: number; scaleY?: number; skewX?: number; skewY?: number;
  offsetX?: number; offsetY?: number;
  width?: number; height?: number; cornerRadius?: number;
  radius?: number; radiusX?: number; radiusY?: number;
  points?: number[]; closed?: boolean;
  data?: string;
  text?: string; fontSize?: number; fontFamily?: string;
  src?: string;
  fill?: string; stroke?: string; strokeWidth?: number; dash?: number[]; opacity?: number;
  listening?: boolean;
  svg: SvgMeta;
}

export interface KonvaNodeConfig {
  className: KonvaClassName;
  attrs: KonvaAttrs;
  children?: KonvaNodeConfig[];
}

/** Konva draws Text from the top of the line box; SVG positions the baseline. */
export const TEXT_ASCENT = 0.8;
const PRESENTATION = ["fill", "stroke", "stroke-width", "stroke-dasharray", "opacity"] as const;
const INHERITED = ["fill", "stroke", "stroke-width", "stroke-dasharray"] as const;

// ---------- numbers and affine matrices ([a b c d e f], SVG convention) ----------

type Mat = [number, number, number, number, number, number];
const IDENTITY: Mat = [1, 0, 0, 1, 0, 0];
const EPS = 1e-6;

const clean = (v: number): number => {
  const r = Math.round(v * 1e6) / 1e6;
  return Object.is(r, -0) ? 0 : r;
};
export const svgNum = (v: number): string => String(clean(Math.round(v * 1e4) / 1e4));

function num(s: string | undefined): number | undefined {
  if (s === undefined) return undefined;
  const t = s.trim();
  if (!/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?(px)?$/.test(t)) return undefined;
  return parseFloat(t);
}
function numList(s: string): number[] | undefined {
  const parts = s.trim().split(/[\s,]+/).filter(p => p.length > 0);
  const out: number[] = [];
  for (const p of parts) {
    const n = num(p);
    if (n === undefined) return undefined;
    out.push(n);
  }
  return out;
}

function mul(m: Mat, n: Mat): Mat {
  return [
    m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
    m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
    m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5],
  ];
}
const translate = (x: number, y: number): Mat => [1, 0, 0, 1, x, y];
function rotateDeg(deg: number): Mat {
  const r = deg * Math.PI / 180, c = Math.cos(r), s = Math.sin(r);
  return [c, s, -s, c, 0, 0];
}

/** Parses an SVG transform list; undefined when it cannot be read. */
export function parseTransform(s: string | undefined): Mat | undefined {
  if (s === undefined || s.trim() === "") return IDENTITY;
  let m: Mat = IDENTITY;
  const re = /\s*([a-zA-Z]+)\s*\(([^)]*)\)\s*,?/gy;
  let consumed = 0;
  for (let hit = re.exec(s); hit; hit = re.exec(s)) {
    consumed = re.lastIndex;
    const fn = hit[1] as string;
    const a = numList(hit[2] as string);
    if (!a) return undefined;
    const [p0 = 0, p1, p2, p3 = 0, p4 = 0, p5 = 0] = a;
    let t: Mat;
    if (fn === "matrix" && a.length === 6) t = [p0, p1 ?? 0, p2 ?? 0, p3, p4, p5];
    else if (fn === "translate" && a.length <= 2) t = translate(p0, p1 ?? 0);
    else if (fn === "scale" && a.length <= 2) t = [p0, 0, 0, p1 ?? p0, 0, 0];
    else if (fn === "rotate" && (a.length === 1 || a.length === 3)) {
      t = a.length === 3
        ? mul(mul(translate(p1 ?? 0, p2 ?? 0), rotateDeg(p0)), translate(-(p1 ?? 0), -(p2 ?? 0)))
        : rotateDeg(p0);
    } else if (fn === "skewX" && a.length === 1) t = [1, 0, Math.tan(p0 * Math.PI / 180), 1, 0, 0];
    else if (fn === "skewY" && a.length === 1) t = [1, Math.tan(p0 * Math.PI / 180), 0, 1, 0, 0];
    else return undefined;
    m = mul(m, t);
  }
  return consumed === s.length || s.slice(consumed).trim() === "" ? m : undefined;
}

interface NodeTransform { x: number; y: number; rotation: number; scaleX: number; scaleY: number; skewX: number; skewY: number }

/** Same decomposition as Konva.Transform#decompose (rotation in degrees). */
export function decompose(m: Mat): NodeTransform {
  const [a, b, c, d, e, f] = m;
  const delta = a * d - b * c;
  const out: NodeTransform = { x: e, y: f, rotation: 0, scaleX: 0, scaleY: 0, skewX: 0, skewY: 0 };
  if (a !== 0 || b !== 0) {
    const r = Math.hypot(a, b);
    out.rotation = b > 0 ? Math.acos(a / r) : -Math.acos(a / r);
    out.scaleX = r;
    out.scaleY = delta / r;
    out.skewX = (a * c + b * d) / delta;
  } else if (c !== 0 || d !== 0) {
    const s = Math.hypot(c, d);
    out.rotation = Math.PI / 2 - (d > 0 ? Math.acos(-c / s) : -Math.acos(c / s));
    out.scaleX = delta / s;
    out.scaleY = s;
    out.skewY = (a * c + b * d) / delta;
  }
  out.rotation = out.rotation * 180 / Math.PI;
  return {
    x: clean(out.x), y: clean(out.y), rotation: clean(out.rotation),
    scaleX: clean(out.scaleX), scaleY: clean(out.scaleY), skewX: clean(out.skewX), skewY: clean(out.skewY),
  };
}

/** Same composition as Konva.Node#getTransform, without the offset. */
export function compose(a: KonvaAttrs): Mat {
  const k: Mat = [1, a.skewY ?? 0, a.skewX ?? 0, 1, 0, 0];
  return mul(mul(mul(translate(a.x ?? 0, a.y ?? 0), rotateDeg(a.rotation ?? 0)), k), [a.scaleX ?? 1, 0, 0, a.scaleY ?? 1, 0, 0]);
}

function setTransform(attrs: KonvaAttrs, m: Mat): void {
  const t = decompose(m);
  attrs.x = t.x;
  attrs.y = t.y;
  if (t.rotation !== 0) attrs.rotation = t.rotation;
  if (t.scaleX !== 1) attrs.scaleX = t.scaleX;
  if (t.scaleY !== 1) attrs.scaleY = t.scaleY;
  if (t.skewX !== 0) attrs.skewX = t.skewX;
  if (t.skewY !== 0) attrs.skewY = t.skewY;
}

// ---------- paint inheritance ----------

interface Paint { fill: string; stroke: string; strokeWidth: number; dash: string }
const DEFAULT_PAINT: Paint = { fill: "black", stroke: "none", strokeWidth: 1, dash: "none" };

/** Presentation attributes and style declarations of one element. */
function ownPresentation(el: XmlElement): { props: Map<string, string>; rest: Array<[string, string]> } {
  const props = new Map<string, string>();
  const rest: Array<[string, string]> = [];
  for (const [k, v] of el.attrs) {
    if ((PRESENTATION as readonly string[]).includes(k)) props.set(k, v.trim());
    else if (k === "style") {
      const keep: string[] = [];
      for (const decl of v.split(";")) {
        const i = decl.indexOf(":");
        if (i < 0) continue;
        const key = decl.slice(0, i).trim(), val = decl.slice(i + 1).trim();
        if ((PRESENTATION as readonly string[]).includes(key)) props.set(key, val);
        else if (key) keep.push(key + ":" + val);
      }
      if (keep.length > 0) rest.push(["style", keep.join(";")]);
    } else rest.push([k, v]);
  }
  return { props, rest };
}

function normDash(v: string): string {
  if (v === "none") return "none";
  const n = numList(v);
  return n && n.length > 0 ? n.map(svgNum).join(" ") : "none";
}

function applyPaint(ctx: Paint, props: Map<string, string>): Paint | undefined {
  const next = { ...ctx };
  const fill = props.get("fill"), stroke = props.get("stroke");
  if (fill !== undefined && fill !== "inherit") next.fill = fill;
  if (stroke !== undefined && stroke !== "inherit") next.stroke = stroke;
  const sw = props.get("stroke-width");
  if (sw !== undefined) {
    const n = num(sw);
    if (n === undefined) return undefined;
    next.strokeWidth = n;
  }
  const dash = props.get("stroke-dasharray");
  if (dash !== undefined) next.dash = normDash(dash);
  return next;
}

function paintToAttrs(attrs: KonvaAttrs, p: Paint): void {
  if (p.fill !== "none") attrs.fill = p.fill;
  if (p.stroke !== "none") attrs.stroke = p.stroke;
  attrs.strokeWidth = p.strokeWidth;
  if (p.dash !== "none") {
    const d = numList(p.dash);
    if (d) attrs.dash = d;
  }
}

function paintFromAttrs(a: KonvaAttrs): Paint {
  return {
    fill: a.fill ?? "none",
    stroke: a.stroke ?? "none",
    strokeWidth: a.strokeWidth ?? 1,
    dash: a.dash && a.dash.length > 0 ? a.dash.map(svgNum).join(" ") : "none",
  };
}

// ---------- SVG -> Konva ----------

function rawNode(el: XmlElement): KonvaNodeConfig {
  return { className: "Group", attrs: { listening: false, svg: { tag: el.name, extra: [], own: [], raw: writeXml([el]) } } };
}

function opacityOf(props: Map<string, string>): number | undefined | null {
  const o = props.get("opacity");
  if (o === undefined) return undefined;
  const n = num(o);
  return n === undefined ? null : n;
}

function convert(el: XmlElement, ctx: Paint): KonvaNodeConfig {
  const { props, rest } = ownPresentation(el);
  const paint = applyPaint(ctx, props);
  const transform = parseTransform(getAttr(el, "transform"));
  const opacity = opacityOf(props);
  if (!paint || !transform || opacity === null) return rawNode(el);
  if (Math.abs(transform[0] * transform[3] - transform[1] * transform[2]) < 1e-12) return rawNode(el);
  const own = [...props.keys()];
  const geometryKeys = new Set<string>(["transform"]);
  const g = (k: string): number | undefined | null => {
    geometryKeys.add(k);
    const v = getAttr(el, k);
    if (v === undefined) return undefined;
    const n = num(v);
    return n === undefined ? null : n;
  };
  const meta: SvgMeta = { tag: el.name, extra: [], own };
  const attrs: KonvaAttrs = { svg: meta };
  let className: KonvaClassName;
  let origin: [number, number] | null = null;

  switch (el.name) {
    case "g": {
      className = "Group";
      break;
    }
    case "rect": {
      const x = g("x"), y = g("y"), w = g("width"), h = g("height"), rx = g("rx"), ry = g("ry");
      if (x === null || y === null || w == null || h == null || rx === null || ry === null) return rawNode(el);
      if (rx !== undefined && ry !== undefined && rx !== ry) return rawNode(el);
      className = "Rect";
      origin = [x ?? 0, y ?? 0];
      attrs.width = w; attrs.height = h;
      const r = rx ?? ry;
      if (r !== undefined) attrs.cornerRadius = r;
      break;
    }
    case "circle": {
      const cx = g("cx"), cy = g("cy"), r = g("r");
      if (cx === null || cy === null || r == null) return rawNode(el);
      className = "Circle";
      origin = [cx ?? 0, cy ?? 0];
      attrs.radius = r;
      break;
    }
    case "ellipse": {
      const cx = g("cx"), cy = g("cy"), rx = g("rx"), ry = g("ry");
      if (cx === null || cy === null || rx == null || ry == null) return rawNode(el);
      className = "Ellipse";
      origin = [cx ?? 0, cy ?? 0];
      attrs.radiusX = rx; attrs.radiusY = ry;
      break;
    }
    case "line": {
      const x1 = g("x1"), y1 = g("y1"), x2 = g("x2"), y2 = g("y2");
      if (x1 === null || y1 === null || x2 === null || y2 === null) return rawNode(el);
      className = "Line";
      attrs.points = [x1 ?? 0, y1 ?? 0, x2 ?? 0, y2 ?? 0];
      break;
    }
    case "polyline":
    case "polygon": {
      geometryKeys.add("points");
      const pts = numList(getAttr(el, "points") ?? "");
      if (!pts || pts.length % 2 !== 0) return rawNode(el);
      className = "Line";
      attrs.points = pts;
      if (el.name === "polygon") attrs.closed = true;
      break;
    }
    case "path": {
      geometryKeys.add("d");
      const d = getAttr(el, "d");
      if (d === undefined) return rawNode(el);
      className = "Path";
      attrs.data = d;
      break;
    }
    case "image": {
      const x = g("x"), y = g("y"), w = g("width"), h = g("height");
      if (x === null || y === null || w == null || h == null) return rawNode(el);
      const hrefAttr = getAttr(el, "href") !== undefined ? "href" : getAttr(el, "xlink:href") !== undefined ? "xlink:href" : undefined;
      if (!hrefAttr) return rawNode(el);
      geometryKeys.add(hrefAttr);
      className = "Image";
      origin = [x ?? 0, y ?? 0];
      attrs.width = w; attrs.height = h;
      attrs.src = getAttr(el, hrefAttr) as string;
      meta.hrefAttr = hrefAttr;
      break;
    }
    case "text": {
      if (el.children.some(c => c.type !== "text")) return rawNode(el);
      const x = g("x"), y = g("y"), fs = g("font-size");
      if (x === null || y === null || fs === null) return rawNode(el);
      geometryKeys.add("font-family");
      className = "Text";
      origin = [x ?? 0, y ?? 0];
      attrs.text = el.children.map(c => (c.type === "text" ? c.text : "")).join("");
      attrs.fontSize = fs ?? 16;
      const ff = getAttr(el, "font-family");
      if (ff !== undefined) attrs.fontFamily = ff;
      attrs.offsetY = clean(attrs.fontSize * TEXT_ASCENT);
      if (fs !== undefined) meta.own.push("font-size");
      break;
    }
    default:
      return rawNode(el);
  }

  const id = getAttr(el, "id");
  if (id !== undefined) { attrs.id = id; geometryKeys.add("id"); }
  for (const [k, v] of rest) if (!geometryKeys.has(k)) meta.extra.push([k, v]);
  setTransform(attrs, origin ? mul(transform, translate(origin[0], origin[1])) : transform);
  if (opacity !== undefined) attrs.opacity = opacity;

  if (className === "Group") {
    // Group paint stays on the group (verbatim) and flows to children.
    for (const k of INHERITED) {
      const v = props.get(k);
      if (v !== undefined) meta.extra.push([k, v]);
    }
    meta.own = own.filter(k => k === "opacity");
    return { className, attrs, children: convertChildren(el.children, paint) };
  }
  // SVG images take no fill or stroke; Konva would paint a box behind them.
  if (className !== "Image") paintToAttrs(attrs, paint);
  return { className, attrs };
}

function convertChildren(nodes: XmlNode[], ctx: Paint): KonvaNodeConfig[] {
  const out: KonvaNodeConfig[] = [];
  for (const n of nodes) {
    if (n.type === "element") out.push(convert(n, ctx));
    else if (n.type === "raw") out.push({ className: "Group", attrs: { listening: false, svg: { tag: "#raw", extra: [], own: [], raw: n.text } } });
    // Whitespace between elements carries no meaning in SVG artwork.
  }
  return out;
}

/** Parses an SVG document into a Konva node tree rooted at a Group. */
export function svgToKonva(svg: string): KonvaNodeConfig {
  const nodes = parseXml(svg);
  const idx = nodes.findIndex(n => n.type === "element");
  const el = nodes[idx];
  if (!el || el.type !== "element" || el.name !== "svg") throw new Error("artwork is not an <svg> document");
  const { props } = ownPresentation(el);
  const paint = applyPaint(DEFAULT_PAINT, props) ?? DEFAULT_PAINT;
  const meta: SvgMeta = { tag: "svg", extra: el.attrs.map(([k, v]) => [k, v] as [string, string]), own: [] };
  const vb = getAttr(el, "viewBox");
  const vbn = vb ? numList(vb) : undefined;
  if (vbn && vbn.length === 4) meta.viewBox = vbn as [number, number, number, number];
  else {
    const w = num(getAttr(el, "width")), h = num(getAttr(el, "height"));
    if (w !== undefined && h !== undefined) meta.viewBox = [0, 0, w, h];
  }
  const before = nodes.slice(0, idx), after = nodes.slice(idx + 1);
  if (before.length > 0) meta.prolog = writeXml(before);
  if (after.length > 0) meta.epilog = writeXml(after);
  return { className: "Group", attrs: { x: 0, y: 0, svg: meta }, children: convertChildren(el.children, paint) };
}

// ---------- Konva -> SVG ----------

const isIdentity = (m: Mat): boolean => m.every((v, i) => Math.abs(v - (IDENTITY[i] as number)) < EPS);
function rigid(a: KonvaAttrs): boolean {
  return Math.abs((a.scaleX ?? 1) - 1) < EPS && Math.abs((a.scaleY ?? 1) - 1) < EPS
    && Math.abs(a.skewX ?? 0) < EPS && Math.abs(a.skewY ?? 0) < EPS;
}
const exact = (v: number): string => String(clean(v));
/**
 * A non-rigid node transform written in Konva's own factor order, at full
 * precision, so re-importing yields the same decomposition.
 */
function matrixAttr(a: KonvaAttrs): string {
  if (Math.abs(a.skewY ?? 0) >= EPS) return "matrix(" + compose(a).map(exact).join(" ") + ")";
  const parts: string[] = [];
  if (Math.abs(a.x ?? 0) >= EPS || Math.abs(a.y ?? 0) >= EPS) parts.push("translate(" + exact(a.x ?? 0) + " " + exact(a.y ?? 0) + ")");
  if (Math.abs(a.rotation ?? 0) >= EPS) parts.push("rotate(" + exact(a.rotation ?? 0) + ")");
  if (Math.abs(a.skewX ?? 0) >= EPS) parts.push("skewX(" + exact(Math.atan(a.skewX ?? 0) * 180 / Math.PI) + ")");
  parts.push("scale(" + exact(a.scaleX ?? 1) + " " + exact(a.scaleY ?? 1) + ")");
  return parts.join(" ");
}

function groupTransform(a: KonvaAttrs): string | undefined {
  const m = compose(a);
  if (isIdentity(m)) return undefined;
  if (!rigid(a)) return matrixAttr(a);
  const rot = a.rotation ?? 0;
  const t = "translate(" + svgNum(a.x ?? 0) + " " + svgNum(a.y ?? 0) + ")";
  return Math.abs(rot) < EPS ? t : (Math.abs(a.x ?? 0) < EPS && Math.abs(a.y ?? 0) < EPS ? "" : t + " ") + "rotate(" + svgNum(rot) + ")";
}

function paintAttrs(a: KonvaAttrs, inherited: Paint, out: Array<[string, string]>): void {
  const p = paintFromAttrs(a);
  const own = a.svg.own;
  if (own.includes("fill") || p.fill !== inherited.fill) out.push(["fill", p.fill]);
  if (own.includes("stroke") || p.stroke !== inherited.stroke) out.push(["stroke", p.stroke]);
  if (p.stroke !== "none" || own.includes("stroke-width")) {
    if (own.includes("stroke-width") || p.strokeWidth !== inherited.strokeWidth) out.push(["stroke-width", svgNum(p.strokeWidth)]);
  }
  if (own.includes("stroke-dasharray") || p.dash !== inherited.dash) out.push(["stroke-dasharray", p.dash]);
}

function exportNode(n: KonvaNodeConfig, ctx: Paint): XmlNode | string {
  const a = n.attrs, meta = a.svg;
  if (meta.raw !== undefined) return meta.raw;
  const out: Array<[string, string]> = [];
  if (a.id !== undefined) out.push(["id", a.id]);

  if (n.className === "Group") {
    const t = groupTransform(a);
    if (t) out.push(["transform", t]);
    if (a.opacity !== undefined && (meta.own.includes("opacity") || a.opacity !== 1)) out.push(["opacity", svgNum(a.opacity)]);
    out.push(...meta.extra);
    const props = new Map(meta.extra.filter(([k]) => (INHERITED as readonly string[]).includes(k)));
    const childCtx = applyPaint(ctx, props) ?? ctx;
    const children = (n.children ?? []).map(c => exportNode(c, childCtx));
    return { type: "element", name: meta.tag, attrs: out, children: children.map(c => (typeof c === "string" ? { type: "raw", text: c } : c)) };
  }

  // Shapes whose SVG geometry carries its own origin (x/y or cx/cy).
  const originShape = n.className === "Rect" || n.className === "Circle" || n.className === "Ellipse"
    || n.className === "Image" || n.className === "Text";
  let ox = 0, oy = 0;
  if (originShape) {
    if (rigid(a)) {
      ox = a.x ?? 0; oy = a.y ?? 0;
      const rot = a.rotation ?? 0;
      if (Math.abs(rot) >= EPS) out.push(["transform", "rotate(" + svgNum(rot) + " " + svgNum(ox) + " " + svgNum(oy) + ")"]);
    } else out.push(["transform", matrixAttr(a)]);
  } else {
    const t = groupTransform(a);
    if (t) out.push(["transform", t]);
  }
  const geo: Array<[string, string]> = [];
  const children: XmlNode[] = [];
  switch (n.className) {
    case "Rect":
      geo.push(["x", svgNum(ox)], ["y", svgNum(oy)], ["width", svgNum(a.width ?? 0)], ["height", svgNum(a.height ?? 0)]);
      if (a.cornerRadius !== undefined) geo.push(["rx", svgNum(a.cornerRadius)]);
      break;
    case "Circle":
      geo.push(["cx", svgNum(ox)], ["cy", svgNum(oy)], ["r", svgNum(a.radius ?? 0)]);
      break;
    case "Ellipse":
      geo.push(["cx", svgNum(ox)], ["cy", svgNum(oy)], ["rx", svgNum(a.radiusX ?? 0)], ["ry", svgNum(a.radiusY ?? 0)]);
      break;
    case "Line": {
      const p = a.points ?? [];
      if (meta.tag === "line" && p.length === 4) geo.push(["x1", svgNum(p[0] as number)], ["y1", svgNum(p[1] as number)], ["x2", svgNum(p[2] as number)], ["y2", svgNum(p[3] as number)]);
      else {
        const pairs: string[] = [];
        for (let i = 0; i + 1 < p.length; i += 2) pairs.push(svgNum(p[i] as number) + "," + svgNum(p[i + 1] as number));
        geo.push(["points", pairs.join(" ")]);
      }
      break;
    }
    case "Path":
      geo.push(["d", a.data ?? ""]);
      break;
    case "Image":
      geo.push(["x", svgNum(ox)], ["y", svgNum(oy)], ["width", svgNum(a.width ?? 0)], ["height", svgNum(a.height ?? 0)]);
      geo.push([meta.hrefAttr ?? "href", a.src ?? ""]);
      break;
    case "Text":
      geo.push(["x", svgNum(ox)], ["y", svgNum(oy)]);
      if (meta.own.includes("font-size") || (a.fontSize ?? 16) !== 16) geo.push(["font-size", svgNum(a.fontSize ?? 16)]);
      if (a.fontFamily !== undefined) geo.push(["font-family", a.fontFamily]);
      children.push({ type: "text", text: a.text ?? "" });
      break;
  }
  const tag = n.className === "Line" ? (meta.tag === "line" || meta.tag === "polyline" || meta.tag === "polygon" ? meta.tag : a.closed ? "polygon" : "polyline")
    : meta.tag;
  const paint: Array<[string, string]> = [];
  if (n.className !== "Image") paintAttrs(a, ctx, paint);
  const opacity: Array<[string, string]> = a.opacity !== undefined && (meta.own.includes("opacity") || a.opacity !== 1) ? [["opacity", svgNum(a.opacity)]] : [];
  return { type: "element", name: tag, attrs: [...geo, ...out, ...paint, ...opacity, ...meta.extra], children };
}

/** Serialises a Konva node tree produced by svgToKonva back to an SVG document. */
export function konvaToSvg(root: KonvaNodeConfig): string {
  const meta = root.attrs.svg;
  if (meta.tag !== "svg") throw new Error("root node is not an <svg> group");
  const rootProps = new Map(meta.extra.filter(([k]) => (INHERITED as readonly string[]).includes(k)));
  const ctx = applyPaint(DEFAULT_PAINT, rootProps) ?? DEFAULT_PAINT;
  const children: XmlNode[] = (root.children ?? []).map(c => {
    const x = exportNode(c, ctx);
    return typeof x === "string" ? { type: "raw", text: x } : x;
  });
  return (meta.prolog ?? "") + writeXml([{ type: "element", name: "svg", attrs: meta.extra, children }]) + (meta.epilog ?? "");
}

// ---------- editing helpers ----------

export interface ArtNodeRef { path: number[]; node: KonvaNodeConfig }

/** Every drawable leaf (shapes and images), depth-first, with its child-index path. */
export function listArtNodes(root: KonvaNodeConfig): ArtNodeRef[] {
  const out: ArtNodeRef[] = [];
  const walk = (n: KonvaNodeConfig, path: number[]): void => {
    if (n.attrs.svg.raw !== undefined) return;
    if (n.className === "Group") (n.children ?? []).forEach((c, i) => walk(c, [...path, i]));
    else out.push({ path, node: n });
  };
  walk(root, []);
  return out;
}

export function getArtNode(root: KonvaNodeConfig, path: number[]): KonvaNodeConfig | undefined {
  let n: KonvaNodeConfig | undefined = root;
  for (const i of path) n = n?.children?.[i];
  return n;
}

/** Returns a new tree with attrs patched on the node at `path` (structural sharing elsewhere). */
export function updateArtNode(root: KonvaNodeConfig, path: number[], patch: Partial<Omit<KonvaAttrs, "svg">>): KonvaNodeConfig {
  if (path.length === 0) return { ...root, attrs: { ...root.attrs, ...patch } as KonvaAttrs };
  const [head, ...tail] = path;
  const kids = root.children ?? [];
  const child = kids[head as number];
  if (!child) throw new Error("no art node at path " + path.join("/"));
  const next = kids.slice();
  next[head as number] = updateArtNode(child, tail, patch);
  return { ...root, children: next };
}

/** The artwork's viewBox (or width/height when no viewBox is given). */
export function artViewBox(root: KonvaNodeConfig): [number, number, number, number] {
  const vb = root.attrs.svg.viewBox;
  if (!vb) throw new Error("artwork has neither a viewBox nor numeric width/height");
  return vb;
}
