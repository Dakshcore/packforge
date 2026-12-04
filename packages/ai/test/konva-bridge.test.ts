import { test } from "node:test";
import assert from "node:assert/strict";
import {
  MockProvider, ReplicateArtwork, svgToKonva, konvaToSvg, listArtNodes, updateArtNode, getArtNode,
  compose, parseTransform, placeViewBox, composeSheetSvg, panelBox,
  type ArtworkRequest, type DesignDirection, type KonvaNodeConfig, type FetchLike,
} from "../src/index.ts";
import { instantiate, toSvg, sheetBounds } from "../../dielines/src/index.ts";

// SVG -> Konva -> SVG -> Konva must be a fixed point, and the second export
// must be byte-identical to the first.
function roundTrip(svg: string): { k1: KonvaNodeConfig; out: string; k2: KonvaNodeConfig } {
  const k1 = svgToKonva(svg);
  const out = konvaToSvg(k1);
  const k2 = svgToKonva(out);
  assert.deepEqual(k2, k1, "re-imported tree differs");
  assert.equal(konvaToSvg(k2), out, "export is not idempotent");
  return { k1, out, k2 };
}

const dir = (motif: DesignDirection["motif"], minimalism = 90): DesignDirection =>
  ({ id: "d", name: "n", rationale: "r", minimalism, seed: 1234, palette: ["#f2ead9", "#23301c", "#c96f4a"], motif });
const req = (d: DesignDirection): ArtworkRequest => ({ direction: d, panelId: "front", role: "body", widthMm: 90, heightMm: 150, productName: "P" });

test("mock provider artwork round-trips for every motif with fills intact", async () => {
  for (const motif of ["typographic", "geometric", "organic", "stripe", "frame"] as const) {
    const svg = await new MockProvider().generatePanelArtwork(req(dir(motif)));
    const { k1 } = roundTrip(svg);
    assert.deepEqual(k1.attrs.svg.viewBox, [0, 0, 90, 150]);
    const leaves = listArtNodes(k1);
    assert.ok(leaves.length >= 2, motif + ": expected background + shapes");
    // Background rect is the first leaf and keeps its exact size and colour.
    const bg = leaves[0]!.node;
    assert.equal(bg.className, "Rect");
    assert.equal(bg.attrs.width, 90);
    assert.equal(bg.attrs.height, 150);
    assert.equal(bg.attrs.fill, "#f2ead9");
    for (const { node } of leaves) assert.ok(typeof node.attrs.x === "number" && typeof node.attrs.y === "number");
  }
});

test("positions, sizes, fills and transforms map onto Konva attrs", () => {
  const svg = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 200 100\">" +
    "<rect x=\"10\" y=\"20\" width=\"30\" height=\"40\" rx=\"2\" fill=\"#ff0000\"/>" +
    "<ellipse cx=\"50\" cy=\"60\" rx=\"12\" ry=\"7.2\" transform=\"rotate(30 50 60)\" fill=\"#00aa00\" opacity=\"0.85\"/>" +
    "<g transform=\"translate(5 6)\" fill=\"#0000ff\"><circle cx=\"1\" cy=\"2\" r=\"3\"/></g>" +
    "<polygon points=\"0,0 10,0 10,10\" fill=\"none\" stroke=\"#123456\" stroke-width=\"1.5\"/>" +
    "<rect x=\"0\" y=\"0\" width=\"10\" height=\"10\" style=\"fill:#abcdef;opacity:0.5\" data-role=\"chip\"/>" +
    "</svg>";
  const { k1, out } = roundTrip(svg);
  const [rect, ellipse, group, poly, styled] = k1.children!;
  assert.deepEqual({ ...rect!.attrs, svg: undefined }, { x: 10, y: 20, width: 30, height: 40, cornerRadius: 2, fill: "#ff0000", strokeWidth: 1, svg: undefined });
  assert.equal(ellipse!.className, "Ellipse");
  assert.equal(ellipse!.attrs.x, 50);
  assert.equal(ellipse!.attrs.y, 60);
  assert.equal(ellipse!.attrs.rotation, 30);
  assert.equal(ellipse!.attrs.radiusY, 7.2);
  assert.equal(ellipse!.attrs.opacity, 0.85);
  assert.equal(group!.attrs.x, 5);
  const circle = group!.children![0]!;
  assert.equal(circle.attrs.fill, "#0000ff", "fill is inherited from the group");
  assert.equal(circle.attrs.x, 1);
  assert.deepEqual(poly!.attrs.points, [0, 0, 10, 0, 10, 10]);
  assert.equal(poly!.attrs.closed, true);
  assert.equal(poly!.attrs.fill, undefined);
  assert.equal(poly!.attrs.stroke, "#123456");
  assert.equal(styled!.attrs.fill, "#abcdef");
  assert.equal(styled!.attrs.opacity, 0.5);
  // The export keeps the original SVG forms.
  assert.match(out, /<rect x="10" y="20" width="30" height="40" rx="2" fill="#ff0000"\/>/);
  assert.match(out, /<ellipse cx="50" cy="60" rx="12" ry="7.2" transform="rotate\(30 50 60\)" fill="#00aa00" opacity="0.85"\/>/);
  assert.match(out, /<g transform="translate\(5 6\)" fill="#0000ff"><circle cx="1" cy="2" r="3"\/><\/g>/);
  assert.match(out, /data-role="chip"/);
});

test("moving and recolouring a node in Konva is written back to SVG", () => {
  const svg = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 100 100\"><rect width=\"100\" height=\"100\" fill=\"#eee\"/>" +
    "<ellipse cx=\"20\" cy=\"30\" rx=\"5\" ry=\"3\" transform=\"rotate(45 20 30)\" fill=\"#c96f4a\"/></svg>";
  const k = svgToKonva(svg);
  const path = listArtNodes(k)[1]!.path;
  const moved = updateArtNode(k, path, { x: 70.25, y: 80.5, fill: "#112233" });
  assert.equal(getArtNode(k, path)!.attrs.x, 20, "original tree is not mutated");
  const out = konvaToSvg(moved);
  assert.match(out, /<ellipse cx="70.25" cy="80.5" rx="5" ry="3" transform="rotate\(45 70.25 80.5\)" fill="#112233"\/>/);
  const back = getArtNode(svgToKonva(out), path)!;
  assert.equal(back.attrs.x, 70.25);
  assert.equal(back.attrs.y, 80.5);
  assert.equal(back.attrs.rotation, 45);
  assert.equal(back.attrs.fill, "#112233");
});

test("embedded data-URI image from the remote provider survives the round trip byte-for-byte", async () => {
  // ~300 KB of pseudo-random bytes so truncation or re-encoding would show.
  const bytes = new Uint8Array(300_000);
  let s = 7;
  for (let i = 0; i < bytes.length; i++) { s = (s * 1103515245 + 12345) >>> 0; bytes[i] = s >>> 24; }
  const fetch: FetchLike = async (url) => {
    if (url.endsWith("/predictions")) return Response.json({ id: "p1", status: "succeeded", output: "https://cdn.example/out.png" });
    return new Response(bytes, { headers: { "content-type": "image/png" } });
  };
  const svg = await new ReplicateArtwork({ token: "t", fetch, pollMs: 1 }).generate(req(dir("organic")));
  const href = /href="([^"]+)"/.exec(svg)![1]!;
  assert.ok(href.startsWith("data:image/png;base64,") && href.length > 400_000);
  const { k1, out } = roundTrip(svg);
  const img = listArtNodes(k1)[0]!.node;
  assert.equal(img.className, "Image");
  assert.equal(img.attrs.src, href);
  assert.equal(img.attrs.width, 360);
  assert.equal(img.attrs.height, 600);
  assert.ok(out.includes("href=\"" + href + "\""));
  assert.match(out, /preserveAspectRatio="xMidYMid slice"/);
  assert.match(out, /^<svg xmlns="http:\/\/www.w3.org\/2000\/svg" width="90mm" height="150mm" viewBox="0 0 360 600">/);
  // Moving the image keeps the payload intact.
  const moved = konvaToSvg(updateArtNode(k1, listArtNodes(k1)[0]!.path, { x: 12, y: -8 }));
  assert.ok(moved.includes("href=\"" + href + "\""));
  assert.match(moved, /<image x="12" y="-8" width="360" height="600" href=/);
  // xlink:href is kept under its own name.
  const xl = roundTrip("<svg xmlns=\"http://www.w3.org/2000/svg\" xmlns:xlink=\"http://www.w3.org/1999/xlink\" viewBox=\"0 0 4 4\"><image x=\"0\" y=\"0\" width=\"4\" height=\"4\" xlink:href=\"data:image/png;base64,AAAA\"/></svg>");
  assert.match(xl.out, /xlink:href="data:image\/png;base64,AAAA"/);
});

test("dieline SVG round-trips: inherited stroke, dash and verbatim prolog/title", () => {
  const graph = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  const svg = toSvg(graph);
  const { k1, out } = roundTrip(svg);
  assert.ok(out.startsWith("<?xml version=\"1.0\" encoding=\"UTF-8\"?>"));
  assert.match(out, /<title>PackForge dieline STE v[^<]+<\/title>/);
  const cut = k1.children!.find(c => c.attrs.svg.extra.some(([k, v]) => k === "id" || (k === "data-spot-color" && v === "CUT")))!;
  const cutPath = cut.children![0]!;
  assert.equal(cutPath.className, "Path");
  assert.equal(cutPath.attrs.stroke, "#FF00AA");
  assert.equal(cutPath.attrs.strokeWidth, 0.25);
  assert.equal(cutPath.attrs.fill, undefined);
  const crease = k1.children!.find(c => c.attrs.svg.extra.some(([k, v]) => k === "data-spot-color" && v === "CREASE"))!;
  assert.deepEqual(crease.children![0]!.attrs.dash, [3, 2]);
  // Inherited paint is not repeated on every path.
  assert.ok(!/<path d="[^"]*" stroke=/.test(out));
  assert.ok(out.includes("stroke-dasharray=\"3 2\""));
});

test("unsupported markup is kept verbatim and never rendered", () => {
  const defs = "<defs><linearGradient id=\"g\"><stop offset=\"0\" stop-color=\"#fff\"/></linearGradient></defs>";
  const svg = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 10 10\">" + defs +
    "<!-- note --><rect width=\"50%\" height=\"10\"/><rect width=\"10\" height=\"10\" fill=\"url(#g)\"/></svg>";
  const { k1, out } = roundTrip(svg);
  assert.ok(out.includes(defs));
  assert.ok(out.includes("<!-- note -->"));
  assert.ok(out.includes("<rect width=\"50%\" height=\"10\"/>"));
  assert.equal(k1.children![0]!.attrs.listening, false);
  assert.equal(listArtNodes(k1).length, 1, "only the url(#g) rect is a drawable leaf");
  assert.equal(listArtNodes(k1)[0]!.node.attrs.fill, "url(#g)");
});

test("Konva transform composition reproduces arbitrary SVG matrices", () => {
  const cases = ["matrix(0.8 0.3 -0.4 1.2 15 -7)", "translate(3 4) rotate(-120) scale(2 0.5)", "skewX(20) rotate(10)", "scale(-1 1) translate(10 0)"];
  for (const t of cases) {
    const m = parseTransform(t)!;
    const k = svgToKonva("<svg viewBox=\"0 0 10 10\"><path d=\"M0 0 L1 1\" transform=\"" + t + "\"/></svg>");
    const got = compose(k.children![0]!.attrs);
    for (let i = 0; i < 6; i++) assert.ok(Math.abs(got[i]! - m[i]!) < 1e-5, t + " component " + i + ": " + got[i] + " vs " + m[i]);
    roundTrip("<svg viewBox=\"0 0 10 10\"><path d=\"M0 0 L1 1\" transform=\"" + t + "\"/><rect width=\"2\" height=\"3\" transform=\"" + t + "\"/></svg>");
  }
});

test("placeViewBox follows preserveAspectRatio", () => {
  assert.deepEqual(placeViewBox([0, 0, 100, 50], { x: 10, y: 20, width: 100, height: 100 }), { x: 10, y: 45, scaleX: 1, scaleY: 1 });
  assert.deepEqual(placeViewBox([0, 0, 100, 50], { x: 0, y: 0, width: 100, height: 100 }, "xMidYMid slice"), { x: -50, y: 0, scaleX: 2, scaleY: 2 });
  assert.deepEqual(placeViewBox([10, 10, 100, 50], { x: 0, y: 0, width: 50, height: 100 }, "none"), { x: -5, y: -20, scaleX: 0.5, scaleY: 2 });
  assert.deepEqual(placeViewBox([0, 0, 360, 600], { x: 0, y: 0, width: 90, height: 150 }, "xMidYMid slice"), { x: 0, y: 0, scaleX: 0.25, scaleY: 0.25 });
});

test("sheet composition places panel artwork in the 3D viewer's UV frame", async () => {
  const graph = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  const b = sheetBounds(graph);
  const front = graph.panels.find(p => p.role === "body")!;
  const pb = panelBox(front);
  const art = await new MockProvider().generatePanelArtwork({ ...req(dir("geometric")), panelId: front.id, widthMm: pb.w, heightMm: pb.h });
  const image = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 4 4\"><image x=\"0\" y=\"0\" width=\"4\" height=\"4\" href=\"data:image/png;base64,iVBORw0KGgo=\"/></svg>";
  const sheet = composeSheetSvg(graph, [{
    panelId: front.id, finishes: [],
    graphics: [{ id: "a", kind: "svg", svg: art, source: "ai" }, { id: "b", kind: "svg", svg: image, source: "ai" }, { id: "bc", kind: "barcode", svg: "", source: "engine" }],
    texts: [{ id: "t", role: "brand", text: "A & B", x: 6, y: 10, fontSizeMm: 4, fontFamily: "Inter", anchor: "start", color: "#111" }],
  }], { pxPerMm: 2 });
  const W = b.maxX - b.minX, H = b.maxY - b.minY;
  assert.ok(sheet.includes("viewBox=\"0 0 " + Math.round(W * 1e4) / 1e4 + " " + Math.round(H * 1e4) / 1e4 + "\""));
  assert.ok(sheet.includes("width=\"" + Math.round(W * 2 * 1e4) / 1e4 + "\""));
  // Panel box: x from sheet minX, y measured down from sheet maxY.
  const nested = "<svg x=\"" + Math.round((pb.minX - b.minX) * 1e4) / 1e4 + "\" y=\"" + Math.round((b.maxY - pb.maxY) * 1e4) / 1e4 + "\" width=\"" + Math.round(pb.w * 1e4) / 1e4 + "\"";
  assert.ok(sheet.includes(nested), "nested artwork at the panel box");
  assert.ok(sheet.includes("href=\"data:image/png;base64,iVBORw0KGgo=\""));
  assert.equal((sheet.match(/<clipPath /g) ?? []).length, graph.panels.length);
  assert.ok(sheet.includes(">A &amp; B</text>"));
  assert.ok(sheet.includes("y=\"" + Math.round((b.maxY - (pb.minY + 10)) * 1e4) / 1e4 + "\""), "text baseline flipped into sheet frame");
  // The composed sheet is itself valid input for the bridge.
  roundTrip(sheet);
});
