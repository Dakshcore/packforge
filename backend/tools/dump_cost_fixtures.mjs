// Dumps test fixtures from the TypeScript code in packages/cost, so the
// Python port (backend/app/domain/cost) is checked against the real thing.
//
//   node backend/tools/dump_cost_fixtures.mjs [output folder]
//
// Needs Node 22.18 or newer (it runs the .ts files directly). No npm install:
// packforge_modules.mjs points "@packforge/*" imports at packages/*/src.
// Writes backend/tests/fixtures/cost_*.json by default.
//
// Re-run it whenever packages/cost or packages/dielines changes.
// tests/test_cost_fixtures.py re-runs it into a temporary folder and fails if
// the committed files differ.
//
// The Python cost model gets the printed area from the dieline engine
// (CostEngine.printed_area_mm2). This script records, for every
// (templateCode, params) the estimate cases use, what packages/cost's
// printedAreaMm2(instantiate(templateCode, params).graph) gives, or the
// message instantiate throws. The Python tests' fake engine answers with
// those, so the cost arithmetic is checked against the TS code end to end.
//
// Inputs and results are stored as JSON *text* (key order and number spelling
// are part of the API's responses). JSON has no NaN, Infinity or -0, so
// `encode` writes those as {"$num": "NaN"} and so on; the Python tests encode
// their results the same way and compare the text.

import "./packforge_modules.mjs";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const cost = await import("@packforge/cost");
const dielines = await import("@packforge/dielines");

const outDir = process.argv[2] ?? join(dirname(fileURLToPath(import.meta.url)), "..", "tests", "fixtures");
mkdirSync(outDir, { recursive: true });

function write(name, data) {
  writeFileSync(join(outDir, name), JSON.stringify(data, null, 2) + "\n");
}

function encode(value) {
  return JSON.stringify(value, (_key, v) => {
    if (typeof v !== "number") return v;
    if (Number.isNaN(v)) return { $num: "NaN" };
    if (v === Infinity) return { $num: "Infinity" };
    if (v === -Infinity) return { $num: "-Infinity" };
    if (Object.is(v, -0)) return { $num: "-0" };
    return v;
  });
}

// String(x), except that -0 keeps its sign. Python's float() reads it back exactly.
const numberText = x => (Object.is(x, -0) ? "-0" : String(x));

// Runs fn and records its encoded result or the message it threw. Only plain
// Errors (the TS code's `throw new Error(...)`) are recorded; anything else
// (a TypeError from a bad case) stops the script.
function outcome(fn) {
  try {
    return { result: encode(fn()) };
  } catch (e) {
    if (e?.constructor !== Error) throw e;
    return { throws: e.message };
  }
}

// xorshift32 with a fixed seed: the "random" cases are the same on every run.
let seed = 0x1d872b41;
function next() {
  seed ^= seed << 13; seed >>>= 0; seed ^= seed >>> 17; seed ^= seed << 5; seed >>>= 0;
  return seed;
}
const pick = list => list[next() % list.length];
const between = (lo, hi, decimals) => Math.round((lo + (next() / 2 ** 32) * (hi - lo)) * 10 ** decimals) / 10 ** decimals;

// -------------------------------------------------------------- materials ---

const lookupCodes = [
  "SBS", "KRAFT", "RECYCLED_BOARD", "CORRUGATED", "MONO_PE", "MET_PET", "sbs", "SBS ", "", "UNOBTAINIUM",
  ...Object.getOwnPropertyNames(Object.prototype), "prototype", "length", "name", "caller", "arguments", "__proto",
];

write("cost_materials.json", {
  substrates: JSON.stringify(cost.SUBSTRATES),
  objectPrototypeNames: Object.getOwnPropertyNames(Object.prototype).sort(),
  // !!SUBSTRATES[code]: whether the TS code accepts the code.
  lookups: lookupCodes.map(code => ({ code, found: Boolean(cost.SUBSTRATES[code]) })),
});

// ------------------------------------------------------------------ model ---

const TS_TEST_INPUT = {
  templateCode: "STE", params: { L: 90, W: 40, H: 150 }, substrate: "SBS", gsm: 350,
  colors: 4, finishes: ["foil"], qtyTiers: [100, 500, 1000, 5000, 25000], targetUnitCostInr: 18,
};
const omit = (obj, key) => { const copy = { ...obj }; delete copy[key]; return copy; };

const TEMPLATE_PARAMS = [
  ["STE", { L: 90, W: 40, H: 150 }],
  ["STE", { L: 62.5, W: 31.25, H: 180.75, boardThickness: 0.4, glueTabWidth: 14 }],
  ["RTE", { L: 120, W: 60, H: 200 }],
  ["AUTO_BOTTOM", { L: 100, W: 70, H: 160 }],
  ["MAILER", { L: 250, W: 180, H: 80 }],
  ["RSC", { L: 400, W: 300, H: 250 }],
  ["TRAY", { L: 300, W: 200, H: 60 }],
  ["TWO_PIECE", { L: 150, W: 150, H: 90 }],
  ["SLEEVE", { L: 180, W: 120, bandHeight: 60 }],
  ["POUCH", { width: 140, height: 220 }],
  ["LABEL", { height: 80, diameter: 66 }],
  ["LABEL", { height: 50, wrapWidth: 210 }],
];

const estimateCases = [
  ["TS test input", TS_TEST_INPUT],
  ["no target", omit(TS_TEST_INPUT, "targetUnitCostInr")],
  ["no finishes, no colours", { ...TS_TEST_INPUT, finishes: [], colors: 0 }],
  ["every finish, 12 colours, zero waste and freight, full margin", {
    ...TS_TEST_INPUT, finishes: ["foil", "emboss", "spot-uv"], colors: 12, wastePct: 0, freightPerKgInr: 0, marginPct: 100,
  }],
  ["fractional options", { ...TS_TEST_INPUT, gsm: 297.5, wastePct: 33.3, freightPerKgInr: 0.5, marginPct: 12.5, targetUnitCostInr: 2.5 }],
  ["unknown finishes cost nothing", { ...TS_TEST_INPUT, finishes: ["varnish", "FOIL", "spot_uv"] }],
  ["duplicate finishes count twice", { ...TS_TEST_INPUT, finishes: ["foil", "foil", "emboss"] }],
  ["inherited finish name: constructor", { ...TS_TEST_INPUT, finishes: ["constructor"] }],
  ["inherited finish name after a real one", { ...TS_TEST_INPUT, finishes: ["foil", "toString"] }],
  ["inherited finish name: __proto__", { ...TS_TEST_INPUT, finishes: ["__proto__", "emboss"], marginPct: 10 }],
  ["inherited substrate name: constructor", { ...TS_TEST_INPUT, substrate: "constructor" }],
  ["inherited substrate name: __proto__", { ...TS_TEST_INPUT, substrate: "__proto__", finishes: [] }],
  ["inherited substrate name: valueOf", { ...TS_TEST_INPUT, substrate: "valueOf", marginPct: 5 }],
  ["unknown substrate", { ...TS_TEST_INPUT, substrate: "UNOBTAINIUM" }],
  ["unknown substrate is reported before an unknown template", { ...TS_TEST_INPUT, substrate: "sbs", templateCode: "NOPE" }],
  ["unknown template", { ...TS_TEST_INPUT, templateCode: "NOPE" }],
  ["missing parameter", { ...TS_TEST_INPUT, params: { L: 90, W: 40 } }],
  ["zero parameter", { ...TS_TEST_INPUT, params: { L: 90, W: 0, H: 150 } }],
  ["label without wrap width or diameter", { ...TS_TEST_INPUT, templateCode: "LABEL", params: { height: 80 } }],
  ["quantity zero divides by zero", { ...TS_TEST_INPUT, qtyTiers: [0] }],
  ["quantity zero with no colours and no finishes", { ...TS_TEST_INPUT, qtyTiers: [0], colors: 0, finishes: [] }],
  ["negative and fractional quantities", { ...TS_TEST_INPUT, qtyTiers: [-100, 2.5, 0.001] }],
  ["huge quantities", { ...TS_TEST_INPUT, qtyTiers: [1e15, 1e300, 9007199254740993] }],
  ["quantities whose amortised costs end in a half cent", { ...TS_TEST_INPUT, qtyTiers: [100000, 900000, 40000, 200000, 8000, 9000, 3600, 1800] }],
  ["tiers in any order, repeated", { ...TS_TEST_INPUT, qtyTiers: [5000, 100, 5000, 1] }],
  ["integer-like parameter keys", { ...TS_TEST_INPUT, params: { H: 150, 2: 1, W: 40, L: 90, 10: 3 } }],
  ["huge dimensions", { ...TS_TEST_INPUT, params: { L: 1e150, W: 1e150, H: 1e150 } }],
  ...TEMPLATE_PARAMS.map(([templateCode, params], i) => [
    `template ${templateCode} ${JSON.stringify(params)}`,
    { ...TS_TEST_INPUT, templateCode, params, substrate: Object.keys(cost.SUBSTRATES)[i % 6] },
  ]),
];

// Random but reproducible inputs inside the API's limits, for broad coverage of the arithmetic.
for (let i = 0; i < 80; i++) {
  const [templateCode, base] = pick(TEMPLATE_PARAMS);
  const params = Object.fromEntries(Object.entries(base).map(([k, v]) => [k, Math.max(5, between(v * 0.3, v * 2.5, pick([0, 1, 2])))]));
  const input = {
    templateCode, params,
    substrate: pick(Object.keys(cost.SUBSTRATES)),
    gsm: pick([80, 200, 250, 300, 350, 400, 297.5, between(60, 600, 1)]),
    colors: next() % 13,
    finishes: ["foil", "emboss", "spot-uv", "varnish"].filter(() => next() % 3 === 0),
    qtyTiers: Array.from({ length: 1 + (next() % 5) }, () => pick([1, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 100000, 1 + (next() % 200000)])),
  };
  if (next() % 2) input.targetUnitCostInr = between(0.5, 200, 2);
  if (next() % 3 === 0) input.wastePct = between(0, 100, pick([0, 1, 2]));
  if (next() % 3 === 0) input.freightPerKgInr = between(0, 200, pick([0, 1, 2]));
  if (next() % 3 === 0) input.marginPct = between(0, 100, pick([0, 1, 2]));
  estimateCases.push([`random ${i}`, input]);
}

// The engine's answer for each (templateCode, params) the cases use.
const areas = new Map();
function recordArea(templateCode, params) {
  const key = templateCode + "\u0000" + JSON.stringify(params);
  if (areas.has(key)) return;
  let entry;
  try {
    entry = { area: numberText(cost.printedAreaMm2(dielines.instantiate(templateCode, params).graph)) };
  } catch (e) {
    if (e?.constructor !== Error) throw e;
    entry = { throws: e.message };
  }
  areas.set(key, { templateCode, params: JSON.stringify(params), ...entry });
}

const estimate = estimateCases.map(([name, input]) => {
  const inputText = JSON.stringify(input);
  const parsed = JSON.parse(inputText); // as the API receives it
  // estimateCost looks the substrate up first and only then builds the dieline.
  const engineCalled = Boolean(cost.SUBSTRATES[parsed.substrate]);
  if (engineCalled) recordArea(parsed.templateCode, parsed.params);
  return { name, input: inputText, engineCalled, ...outcome(() => cost.estimateCost(parsed)) };
});

// printedAreaMm2 on graphs: every template's real panels (only id, role and
// polygon are read), plus hand-made graphs for the edge cases.
const graphCases = TEMPLATE_PARAMS.map(([templateCode, params]) => {
  const graph = dielines.instantiate(templateCode, params).graph;
  return [`${templateCode} ${JSON.stringify(params)}`, { panels: graph.panels.map(p => ({ id: p.id, role: p.role, polygon: p.polygon })) }];
});
const square = [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }, { x: 0, y: 10 }];
graphCases.push(
  ["no panels", { panels: [] }],
  ["clockwise polygon counts positive", { panels: [{ id: "a", role: "body", polygon: [...square].reverse() }] }],
  ["only body, base and lid count", { panels: ["body", "base", "lid", "flap", "glue", "tuck", "dust", "BODY"].map((role, i) => ({ id: "p" + i, role, polygon: square })) }],
  ["degenerate and tiny polygons", { panels: [
    { id: "a", role: "body", polygon: [] },
    { id: "b", role: "body", polygon: [{ x: 1, y: 1 }] },
    { id: "c", role: "lid", polygon: [{ x: 0, y: 0 }, { x: 0.1, y: 0 }, { x: 0.1, y: 0.2 }] },
    { id: "d", role: "base", polygon: [{ x: 1e-200, y: 0 }, { x: 0, y: 1e-200 }, { x: -1e-200, y: 0 }] },
  ] }],
  ["self-intersecting polygon", { panels: [{ id: "a", role: "body", polygon: [{ x: 0, y: 0 }, { x: 10, y: 10 }, { x: 10, y: 0 }, { x: 0, y: 10 }] }] }],
  ["huge coordinates overflow", { panels: [{ id: "a", role: "body", polygon: [{ x: 0, y: 0 }, { x: 1e200, y: 0 }, { x: 1e200, y: 1e200 }] }] }],
);

write("cost_model.json", {
  printedArea: graphCases.map(([name, graph]) => ({ name, graph: JSON.stringify(graph), area: numberText(cost.printedAreaMm2(graph)) })),
  areas: [...areas.values()],
  estimate,
});

// --------------------------------------------------------- sustainability ---

const scoreSubstrates = [...Object.keys(cost.SUBSTRATES), "constructor", "__proto__", "toString", "UNOBTAINIUM", "sbs", ""];
const scoreColors = [0, 1, 4, 5, 6, 12, 13, 40, -1, 4.5, 5.25];
const score = [];
for (const substrate of scoreSubstrates) {
  for (const colors of scoreColors) score.push({ substrate, colors, ...outcome(() => cost.sustainabilityScore(substrate, colors)) });
}

const swapCodes = [...Object.keys(cost.SUBSTRATES), "constructor", "UNOBTAINIUM"];
const swap = [];
for (const substrate of swapCodes) {
  for (const candidate of swapCodes) {
    for (const [unitPriceInr, colors] of [[12.34, 4], [0.01, 6], [1234567.891, 12], [7.005, 5]]) {
      const base = { substrate, unitPriceInr, colors };
      swap.push({ base: JSON.stringify(base), candidate, ...outcome(() => cost.materialSwap(base, candidate)) });
    }
  }
}

write("cost_sustainability.json", { score, swap });
