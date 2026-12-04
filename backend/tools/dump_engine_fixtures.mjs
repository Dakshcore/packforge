// Dumps what the TypeScript engine returns for a set of inputs, so the tests can
// check that the same calls made through services/engine-bridge and
// app.engine.HttpEngineClient give exactly the same answers.
//
//   node backend/tools/dump_engine_fixtures.mjs [output folder]
//
// Needs Node 22.18 or newer (runs packages/*/src/*.ts directly; no npm install).
// Writes backend/tests/fixtures/engine_*.json by default. Re-run it whenever
// packages/dielines, preflight, cost or ai change; tests/test_engine_fixtures.py
// fails while the committed files are out of date.
//
// The functions are called in-process here, the way apps/api calls them. Inputs
// are stored as JSON text, which each side parses itself. Numbers that are not
// finite are written as the strings the bridge uses ("Infinity", "NaN"), and
// errors as {"throws": message} or, for AI calls, {"error": {kind, message}}.
// Preflight's generatedAt (the current time) is left out.

import "./packforge_modules.mjs";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const dielines = await import("@packforge/dielines");
const cost = await import("@packforge/cost");
const preflight = await import("@packforge/preflight");
const ai = await import("@packforge/ai");
const shared = await import("@packforge/shared");

const outDir = process.argv[2] ?? join(dirname(fileURLToPath(import.meta.url)), "..", "tests", "fixtures");
mkdirSync(outDir, { recursive: true });

// Indented down to `depth` levels, one line per value below that: graphs and
// reports stay readable per field without tripling the file size.
function stringify(value, depth, indent = "") {
  if (depth === 0 || value === null || typeof value !== "object") return JSON.stringify(value);
  const inner = indent + "  ";
  const items = Array.isArray(value)
    ? value.map(v => inner + stringify(v, depth - 1, inner))
    : Object.entries(value).map(([k, v]) => inner + JSON.stringify(k) + ": " + stringify(v, depth - 1, inner));
  if (items.length === 0) return JSON.stringify(value);
  const [open, close] = Array.isArray(value) ? ["[", "]"] : ["{", "}"];
  return open + "\n" + items.join(",\n") + "\n" + indent + close;
}

function write(name, data, depth) {
  writeFileSync(join(outDir, name), stringify(data, depth) + "\n");
}

const messageOf = e => (e instanceof Error ? e.message : String(e));
const num = v => (Number.isFinite(v) ? v : String(v));

function outcome(fn) {
  try {
    return { result: fn() };
  } catch (e) {
    return { throws: messageOf(e) };
  }
}

// --------------------------------------------------------------- dielines ---

const templates = Object.values(dielines.REGISTRY).map(t => ({ code: t.code, family: t.family, name: t.name, required: t.required }));

// [name, input JSON text, also run the exporters?]
const dielineCases = [
  // The cases of packages/dielines/test/golden.test.ts and templates2.test.ts.
  ["STE golden", `{"templateCode":"STE","params":{"L":90,"W":40,"H":150}}`, true],
  ["MAILER golden", `{"templateCode":"MAILER","params":{"L":220,"W":160,"H":60}}`, true],
  ["RSC golden", `{"templateCode":"RSC","params":{"L":300,"W":200,"H":150}}`, true],
  ["RTE", `{"templateCode":"RTE","params":{"L":90,"W":40,"H":150}}`, true],
  ["RTE thick board", `{"templateCode":"RTE","params":{"L":100,"W":60,"H":200,"boardThickness":0.6}}`, false],
  ["AUTO_BOTTOM", `{"templateCode":"AUTO_BOTTOM","params":{"L":90,"W":40,"H":150}}`, true],
  ["AUTO_BOTTOM larger", `{"templateCode":"AUTO_BOTTOM","params":{"L":120,"W":50,"H":180}}`, false],
  ["TRAY", `{"templateCode":"TRAY","params":{"L":300,"W":200,"H":150}}`, true],
  ["TRAY shallow", `{"templateCode":"TRAY","params":{"L":120,"W":90,"H":40}}`, false],
  ["TWO_PIECE", `{"templateCode":"TWO_PIECE","params":{"L":100,"W":80,"H":120}}`, true],
  ["TWO_PIECE lid fraction", `{"templateCode":"TWO_PIECE","params":{"L":150,"W":100,"H":90,"lidWallFraction":0.5}}`, false],
  ["SLEEVE", `{"templateCode":"SLEEVE","params":{"L":200,"W":120,"bandHeight":80}}`, true],
  ["SLEEVE small", `{"templateCode":"SLEEVE","params":{"L":60,"W":40,"bandHeight":30,"overlap":16}}`, false],
  ["POUCH", `{"templateCode":"POUCH","params":{"width":100,"height":150}}`, true],
  ["POUCH seal band", `{"templateCode":"POUCH","params":{"width":80,"height":120,"sealBand":12}}`, false],
  ["LABEL diameter", `{"templateCode":"LABEL","params":{"diameter":64,"height":90}}`, true],
  ["LABEL wrap width", `{"templateCode":"LABEL","params":{"wrapWidth":200,"height":120}}`, false],
  // Validation issues are returned, not thrown.
  ["SLEEVE lap below minimum (error issue)", `{"templateCode":"SLEEVE","params":{"L":200,"W":120,"bandHeight":80,"overlap":10}}`, false],
  ["STE tuck too deep (error issue)", `{"templateCode":"STE","params":{"L":90,"W":40,"H":150,"tuckDepth":50}}`, false],
  ["STE very tall (warning issue)", `{"templateCode":"STE","params":{"L":20,"W":20,"H":150}}`, false],
  ["RSC W > L (warning issue)", `{"templateCode":"RSC","params":{"L":200,"W":300,"H":150}}`, false],
  // Number handling: rounding to 0.01 mm, key order, unused params, overflow.
  ["STE with decimals", `{"templateCode":"STE","params":{"L":90.123,"W":40.5,"H":150.005}}`, true],
  ["STE keys in another order plus unused params", `{"templateCode":"STE","params":{"H":150,"extra":5,"W":40,"2":1,"L":90}}`, false],
  // Finite params whose coordinates overflow: Infinity and NaN in the output.
  ["STE so long the sheet width overflows to Infinity", `{"templateCode":"STE","params":{"L":1e306,"W":40,"H":150}}`, true],
  ["STE so long the printed area overflows to Infinity", `{"templateCode":"STE","params":{"L":5e305,"W":40,"H":150}}`, false],
  // ...and one that makes instantiate() throw a misleading message.
  ["STE so wide the tuck depth overflows", `{"templateCode":"STE","params":{"L":1e308,"W":1e308,"H":1}}`, false],
  // instantiate() throws.
  ["unknown template", `{"templateCode":"NOPE","params":{}}`, false],
  ["template codes are case-sensitive", `{"templateCode":"ste","params":{"L":90,"W":40,"H":150}}`, false],
  ["empty template code", `{"templateCode":"","params":{}}`, false],
  ["missing required param", `{"templateCode":"STE","params":{}}`, false],
  ["negative required param", `{"templateCode":"STE","params":{"L":90,"W":40,"H":-1}}`, false],
  ["required param given as a string", `{"templateCode":"STE","params":{"L":"90","W":40,"H":150}}`, false],
  ["LABEL without wrapWidth or diameter", `{"templateCode":"LABEL","params":{"height":90}}`, false],
  // REGISTRY is a plain object, so inherited names are found (see PORTING_NOTES.md).
  ["template code constructor", `{"templateCode":"constructor","params":{}}`, false],
  ["template code __proto__", `{"templateCode":"__proto__","params":{}}`, false],
  ["template code toString", `{"templateCode":"toString","params":{"L":1}}`, false],
];

const ORDER_NAME = "packforge-ckx1q2w3e0000abcd1234efgh-0a1b2c3d";
// A typical export title, then the characters toProofPdf treats specially:
// ( ) \ are removed, anything above U+00FF is cut down to its low byte.
const PDF_TITLES = [ORDER_NAME, "a (b) \\c", "Café 中文 😀"];

function dielineCase([name, input, exports]) {
  const { templateCode, params } = JSON.parse(input);
  const graph = () => dielines.instantiate(templateCode, params).graph;
  const out = {
    name,
    input,
    instantiate: outcome(() => {
      const inst = dielines.instantiate(templateCode, params);
      return { graph: inst.graph, issues: inst.issues, graphHash: dielines.graphHash(inst.graph) };
    }),
    sheetBounds: outcome(() => {
      const sb = dielines.sheetBounds(graph());
      return { minX: num(sb.minX), minY: num(sb.minY), maxX: num(sb.maxX), maxY: num(sb.maxY) };
    }),
    panelAreas: outcome(() => graph().panels.map(p => [p.id, num(Math.abs(dielines.polygonArea(p.polygon)))])),
    printedAreaMm2: outcome(() => num(cost.printedAreaMm2(graph()))),
  };
  if (exports) {
    out.svg = outcome(() => dielines.toSvg(graph()));
    out.dxf = outcome(() => dielines.toDxf(graph()));
    out.cf2 = outcome(() => dielines.toCf2(graph(), ORDER_NAME));
    out.cf2DefaultOrderName = outcome(() => dielines.toCf2(graph()));
    out.proofPdfBase64 = outcome(() => Buffer.from(dielines.toProofPdf(graph(), ORDER_NAME)).toString("base64"));
  }
  return out;
}

const steGraph = dielines.instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
write("engine_dielines.json", {
  templates,
  orderName: ORDER_NAME,
  cases: dielineCases.map(dielineCase),
  // The STE golden case's proof PDF under other titles.
  pdfTitles: PDF_TITLES.map(title => ({ title, pdfBase64: Buffer.from(dielines.toProofPdf(steGraph, title)).toString("base64") })),
}, 3);

// -------------------------------------------------------------- preflight ---

// The document of packages/preflight/test/preflight.test.ts: an STE design with
// one panel of texts and barcodes.
function docWith(panelId, texts, templateCode = "STE", params = { L: 90, W: 40, H: 150 }) {
  const doc = shared.createDesignDocument("pf1", "proj", templateCode, params, "SBS", 350);
  doc.panels = [{
    panelId,
    graphics: texts.filter(t => t.digits).map((t, i) => ({ id: "bc" + i, kind: "barcode", svg: "", source: "engine", digits: t.digits })),
    texts: texts.map((t, i) => ({ id: "tx" + i, role: "marketing", text: "Hi", x: t.x, y: t.y, fontSizeMm: t.fontSizeMm, fontFamily: "Inter", anchor: "start", color: "#000" })),
    finishes: [],
  }];
  return doc;
}

const preflightCases = [
  ["clean doc passes with NOT_RUN entries", docWith("front", [{ x: 10, y: 10, fontSizeMm: 2 }])],
  ["text outside the safe zone", docWith("front", [{ x: 2, y: 10, fontSizeMm: 2 }])],
  ["font below 1 mm", docWith("front", [{ x: 10, y: 10, fontSizeMm: 0.7 }])],
  ["bad barcode checksum", docWith("front", [{ x: 10, y: 10, fontSizeMm: 2, digits: "8901234567891" }])],
  ["good barcode", docWith("front", [{ x: 10, y: 10, fontSizeMm: 2, digits: "8901234567890" }])],
  ["barcode that is not digits", docWith("front", [{ x: 10, y: 10, fontSizeMm: 2, digits: "abc" }])],
  ["decimal positions in the detail text", docWith("front", [{ x: 10.25, y: 3.0000001, fontSizeMm: 1 }, { x: 85, y: 145.5, fontSizeMm: 12 }])],
  ["unknown panel id is skipped", docWith("nope", [{ x: 0, y: 0, fontSizeMm: 0.1 }])],
  ["another template", docWith("front", [{ x: 10, y: 10, fontSizeMm: 3 }], "MAILER", { L: 220, W: 160, H: 60 })],
  ["no panels", shared.createDesignDocument("pf2", "proj", "POUCH", { width: 100, height: 150 }, "PET", 80)],
  ["unknown template", docWith("front", [], "NOPE", {})],
  ["missing panels list", (() => { const d = shared.createDesignDocument("pf3", "proj", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350); delete d.panels; return d; })()],
];

write("engine_preflight.json", {
  cases: preflightCases.map(([name, doc]) => {
    const r = outcome(() => preflight.runPreflight(JSON.parse(JSON.stringify(doc))));
    if (r.result) delete r.result.generatedAt;
    return { name, doc: JSON.stringify(doc), ...r };
  }),
}, 3);

// --------------------------------------------------------------------- AI ---
// Only providers that run offline: the mock, and "remote" with just an OpenAI
// key, whose directions and artwork both come from the mock (copy is the only
// remote part, and the API never asks for copy). Nothing here calls a network.

const MOCK = {};
const COPY_ONLY = { AI_PROVIDER: "remote", OPENAI_API_KEY: "test-key-never-sent" };

// Mirrors the bridge: settings errors are "config", generation errors "provider".
async function aiOutcome(env, generate) {
  let provider;
  try {
    provider = ai.providerFromEnv(env);
  } catch (e) {
    return { error: { kind: "config", message: messageOf(e) } };
  }
  try {
    return { result: { provider: provider.name, ...(await generate(provider)) } };
  } catch (e) {
    return { error: { kind: "provider", message: messageOf(e), provider: provider.name } };
  }
}

const providerEnvs = [
  ["nothing set: mock", {}],
  ["mock", { AI_PROVIDER: "mock" }],
  ["mock ignores keys", { AI_PROVIDER: "mock", OPENAI_API_KEY: "k" }],
  ["remote with an OpenAI key", { AI_PROVIDER: "remote", OPENAI_API_KEY: "k" }],
  ["remote with an OpenAI key and model", { AI_PROVIDER: "remote", OPENAI_API_KEY: "k", OPENAI_MODEL: "gpt-x", OPENAI_BASE_URL: "https://llm.example/v1" }],
  ["remote with a Replicate token and model", { AI_PROVIDER: "remote", REPLICATE_API_TOKEN: "t", REPLICATE_MODEL: "a/b" }],
  ["remote with both", { AI_PROVIDER: "remote", REPLICATE_API_TOKEN: "t", OPENAI_API_KEY: "k" }],
  ["remote without keys", { AI_PROVIDER: "remote" }],
  ["unknown provider", { AI_PROVIDER: "flux" }],
];

const REQ = {
  productName: "Ashwagandha Gummies", category: "supplement",
  brandPalette: ["#f2ead9", "#23301c", "#c96f4a"],
  toneWords: ["calm", "earthy"], minimalism: 50, count: 8, baseSeed: 42,
};
const directionCases = [
  ["directions.test.ts request", MOCK, REQ],
  ["defaults from the API schema", MOCK, { productName: "Chai", category: "beverage", brandPalette: [], toneWords: [], minimalism: 0, count: 6, baseSeed: 1 }],
  ["ten directions", MOCK, { ...REQ, count: 10, minimalism: 100 }],
  ["count above 10 is clamped by the mock", MOCK, { ...REQ, count: 12 }],
  ["negative seed", MOCK, { ...REQ, baseSeed: -5 }],
  ["seed near 2^53 loses precision", MOCK, { ...REQ, baseSeed: 9007199254740991 }],
  ["remote with only an OpenAI key uses the mock grammar", COPY_ONLY, REQ],
  ["a count that is not a number gives no directions", MOCK, { ...REQ, count: "x" }],
  ["misconfigured provider", { AI_PROVIDER: "flux" }, REQ],
];

const firstDirection = (await new ai.MockProvider().generateDirections(REQ))[0];
const direction = (motif, minimalism, palette) => ({ ...firstDirection, motif, minimalism, palette });
const ART = { direction: firstDirection, panelId: "front", role: "body", widthMm: 90, heightMm: 150, productName: "X" };
const artworkCases = [
  ["directions.test.ts request", MOCK, ART],
  ["typographic, minimal", MOCK, { ...ART, direction: direction("typographic", 0, ["#ffffff", "#000000", "#ff0000"]) }],
  ["geometric", MOCK, { ...ART, direction: direction("geometric", 40, ["#112233", "#ffffff"]) }],
  ["organic", MOCK, { ...ART, direction: direction("organic", 60, ["#eeeeee"]) }],
  ["stripe", MOCK, { ...ART, direction: direction("stripe", 80, ["#f2ead9", "#23301c", "#c96f4a"]) }],
  ["frame, maximal", MOCK, { ...ART, direction: direction("frame", 100, ["#f2ead9", "#23301c", "#c96f4a"]) }],
  ["panel id length counts UTF-16 units", MOCK, { ...ART, panelId: "前面😀" }],
  ["decimal sizes", MOCK, { ...ART, widthMm: 90.5, heightMm: 150.25 }],
  ["remote with only an OpenAI key uses mock artwork", COPY_ONLY, ART],
  ["direction without a palette fails in the provider", MOCK, { ...ART, direction: { ...firstDirection, palette: undefined } }],
  ["misconfigured provider", { AI_PROVIDER: "remote" }, ART],
];

const provider = [];
for (const [name, env] of providerEnvs) {
  provider.push({ name, env, ...(await aiOutcome(env, async () => ({}))) });
}
const directions = [];
for (const [name, env, request] of directionCases) {
  const text = JSON.stringify(request);
  directions.push({ name, env, request: text, ...(await aiOutcome(env, async p => ({ directions: await ai.generateDirectionSet(p, JSON.parse(text)) }))) });
}
const artwork = [];
for (const [name, env, request] of artworkCases) {
  const text = JSON.stringify(request);
  artwork.push({ name, env, request: text, ...(await aiOutcome(env, async p => ({ svg: await p.generatePanelArtwork(JSON.parse(text)) }))) });
}
write("engine_ai.json", { provider, directions, artwork }, 3);
