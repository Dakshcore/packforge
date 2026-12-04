// Dumps test fixtures from the TypeScript code in packages/shared, so the
// Python port (backend/app/domain/shared) is checked against the real thing.
//
//   node backend/tools/dump_shared_fixtures.mjs [output folder]
//
// Needs Node 22.18 or newer: it imports packages/shared's .ts files directly
// (Node strips the type annotations). No npm install needed; packages/shared
// has no dependencies. Writes backend/tests/fixtures/shared_*.json by default.
//
// Re-run it whenever packages/shared changes. tests/test_shared_fixtures.py
// re-runs it into a temporary folder and fails if the committed files differ.
//
// Inputs are stored as JSON *text*, which each side parses itself. That is how
// values reach the hash in the API (request bodies and database rows are JSON
// text), and it keeps key order and number spelling exactly as written.

import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import * as shared from "../../packages/shared/src/index.ts";

const outDir = process.argv[2] ?? join(dirname(fileURLToPath(import.meta.url)), "..", "tests", "fixtures");
mkdirSync(outDir, { recursive: true });

function write(name, data) {
  writeFileSync(join(outDir, name), JSON.stringify(data, null, 2) + "\n");
}

// Runs fn and records either its result or the message it threw.
function outcome(fn) {
  try {
    return { result: fn() };
  } catch (e) {
    return { throws: e instanceof Error ? e.message : String(e) };
  }
}

// ---------------------------------------------------------------- hashing ---

const jsonCases = [
  ["empty object", `{}`],
  ["empty array", `[]`],
  ["null", `null`],
  ["booleans", `[true,false]`],
  ["plain string", `"hello"`],
  ["insertion order is kept (keys are not sorted)", `{"b":1,"a":2,"c":{"z":1,"y":2}}`],
  ["integer-like keys move to the front, ascending", `{"b":1,"10":2,"2":3,"a":4,"0":5}`],
  ["keys that are not array indexes keep their place", `{"b":1,"01":2,"-1":3,"1.5":4," 1":5,"1e3":6,"4294967295":7,"4294967294":8,"+1":9,"٣":10}`],
  ["nested integer-like keys", `{"params":{"W":40,"L":90,"3":1,"H":150}}`],
  ["duplicate keys: last value, first position", `{"a":1,"b":2,"a":3}`],
  ["__proto__ is an ordinary key in JSON", `{"__proto__":{"x":1},"y":2}`],
  ["unicode text", `{"é":"café","中文":"包装","emoji":"😀👍🏽","combining":"é"}`],
  ["escaped unicode", String.raw`{"s":"é中😀"}`],
  ["control characters and escapes", String.raw`"\u0000\u0001\u001f\b\f\n\r\t\"\\\/\u007f"`],
  ["line and paragraph separators stay literal", String.raw`"a b c"`],
  ["lone surrogates are escaped", String.raw`["\ud800","\udc00","x\udbffy","\udc00\ud800","😀"]`],
  ["0.1", `0.1`],
  ["0.1 + 0.2", `0.30000000000000004`],
  ["whole-number floats print without .0", `[45.0,45.00,1.0e2,1E2,-3.0,350.0,0.0,1.5e1]`],
  ["around 1e21 and 1e-7", `[1e21,1e+21,999999999999999900000,1e20,123456789012345678901234567890,1e-7,1e-6,0.000001,1.5e-7,1e300]`],
  ["negative zero prints as 0", `[-0,-0.0,-0e5,0]`],
  ["integers beyond 2^53 are rounded like doubles", `[9007199254740991,9007199254740992,9007199254740993,12345678901234567890,-9007199254740993]`],
  ["out-of-range numbers", `[1e400,-1e400,2e-324,5e-324,1.7976931348623157e308]`],
  ["number-like strings stay strings", `["45.0","1e21","-0"]`],
  ["deep nesting", "[".repeat(200) + "]".repeat(200)],
  [
    "design-like document",
    JSON.stringify({
      id: "cmi8k2w3e0000ab12x9y8z7wq", projectId: "p1", templateCode: "STE",
      params: { L: 90.5, W: 40, H: 150 },
      panels: [{
        panelId: "front",
        graphics: [{ id: "g1", kind: "svg", svg: '<svg xmlns="http://www.w3.org/2000/svg">\n  <text>Café "Chai" 😀</text>\n</svg>', source: "ai" }],
        texts: [{ id: "t1", role: "brand", text: "Masala Chai — ₹45", x: 10.25, y: 20, fontSizeMm: 4.5, fontFamily: "Inter", anchor: "middle", color: "#112233" }],
        finishes: [{ id: "f1", kind: "foil", path: "M0 0L10 10Z" }],
      }],
      materials: { substrate: "SBS", gsm: 350 }, version: 3, parentVersionHash: "0a1b2c3d",
    }),
  ],
];

const fnvCases = [
  ["empty string", ""],
  ["one letter", "a"],
  ["FNV test vector", "foobar"],
  ["ASCII sentence", "PackForge carton v2"],
  ["accented", "é"],
  ["emoji (two UTF-16 units)", "😀"],
  ["lone high surrogate", "\ud800"],
  ["CJK", "包装设计"],
  ["long mixed text", "abc😀é".repeat(2000)],
];

// Doubles, given by their exact bits, with JavaScript's String(x).
function numberCases() {
  const view = new DataView(new ArrayBuffer(8));
  const bitsOf = x => { view.setFloat64(0, x); return view.getBigUint64(0).toString(16).padStart(16, "0"); };
  const special = [
    0, -0, 1, -1, 0.1, 0.2, 0.3, 0.1 + 0.2, 1 / 3, 2 / 3, 45, 45.5, 350, 1e21, 1e21 - 65536, 9.999999999999999e20,
    1e20, 1e-7, 1e-6, 9.999999999999999e-8, 1.5e-7, 123456789012345680000, 2 ** 53, 2 ** 53 + 2, 2 ** 53 - 1,
    2 ** 64, 2 ** 70, 5e-324, 2.2250738585072014e-308, 1.7976931348623157e308, Math.PI, Math.E, 72 / 25.4,
    37.29 * 1.005 * 100, 0.5, 1.5, 2.5, 1e16, 1e15, 123e-20, 4.35, 0.000001234, 1.005, 100, 1e100,
    NaN, Infinity, -Infinity,
  ];
  const out = special.map(x => ({ bits: bitsOf(x), string: String(x) }));
  // xorshift32: a fixed seed makes the file reproducible.
  let seed = 0x2545f491;
  const next = () => { seed ^= seed << 13; seed >>>= 0; seed ^= seed >>> 17; seed ^= seed << 5; seed >>>= 0; return seed; };
  for (let i = 0; i < 800; i++) {
    // Any finite double: random bits, skipping NaN and Infinity (all-ones exponent).
    view.setUint32(0, next()); view.setUint32(4, next());
    const x = view.getFloat64(0);
    if (Number.isFinite(x)) out.push({ bits: bitsOf(x), string: String(x) });
  }
  for (let i = 0; i < 800; i++) {
    // Short decimals like prices and dimensions, at every scale.
    const x = ((next() % 2000000) - 1000000) / 10 ** (next() % 12) * 10 ** ((next() % 41) - 20);
    out.push({ bits: bitsOf(x), string: String(x) });
  }
  return out;
}

write("shared_hash.json", {
  json: jsonCases.map(([name, json]) => {
    const value = JSON.parse(json);
    return { name, json, stringified: JSON.stringify(value), hash: shared.canonicalHash(value) };
  }),
  fnv1a: fnvCases.map(([name, text]) => ({ name, text, hash: shared.fnv1a(text) })),
  numbers: numberCases(),
});

// ---------------------------------------------------------------- designs ---

// What Postgres keeps: jsonb stores object keys shortest first, then by bytes,
// and prints them in that order. The TS API reads documents back through Prisma,
// which keeps that order (checked against Prisma 6.19.3); JavaScript then moves
// integer-like keys to the front as it does for every object.
function jsonbText(v) {
  if (Array.isArray(v)) return "[" + v.map(jsonbText).join(",") + "]";
  if (v !== null && typeof v === "object") {
    const keys = Object.keys(v).sort((a, b) =>
      Buffer.byteLength(a) - Buffer.byteLength(b) || Buffer.compare(Buffer.from(a), Buffer.from(b)));
    return "{" + keys.map(k => JSON.stringify(k) + ":" + jsonbText(v[k])).join(",") + "}";
  }
  return JSON.stringify(v);
}

// A mutation is a list of [path, value-as-JSON-text] assignments, applied in order.
function applySets(doc, sets) {
  for (const [path, valueJson] of sets) {
    let target = doc;
    for (const key of path.slice(0, -1)) target = target[key];
    target[path[path.length - 1]] = JSON.parse(valueJson);
  }
}

// A panel as the API's zod schema hands it over: keys in schema order.
const panelJson = JSON.stringify([{
  panelId: "front",
  graphics: [
    { id: "g1", kind: "svg", svg: '<svg viewBox="0 0 10 10">\n<path d="M0 0h10"/></svg>', source: "ai" },
    { id: "g2", kind: "barcode", svg: "<svg/>", source: "engine", digits: "8901234567890" },
  ],
  texts: [{ id: "t1", role: "product-name", text: "Chai 😀 \"Masala\"", x: 12.5, y: 30, fontSizeMm: 6, fontFamily: "Inter", anchor: "start", color: "#000" }],
  finishes: [],
}]);

const createArgs = [
  ["d1", "p1", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350],
  ["cmi8k2w3e0000ab12x9y8z7wq", "cmi8k2w3e0001ab12x9y8z7wr", "MAILER", { L: 90.5, W: 40.0, H: 150, "10": 3, "2": 1 }, "Kraft 300", 300.0],
  ["dé😀", "p", "STE", {}, "SBS — café", 350.5],
];

const chainSteps = [
  { name: "change gsm (packages/shared test)", sets: [[["materials", "gsm"], "400"]] },
  { name: "save panels (POST /designs/:id/versions)", sets: [[["panels"], panelJson]] },
  { name: "save panels and params", sets: [[["panels"], panelJson], [["params"], `{"W":41,"L":90.25,"H":150,"7":1}`]] },
  { name: "no change (reorder)", sets: [] },
];

const designCases = createArgs.map(args => {
  const created = shared.createDesignDocument(...args);
  const chain = [];
  let doc = created;
  for (const step of chainSteps) {
    doc = shared.bumpVersion(doc, d => applySets(d, step.sets));
    chain.push({ name: step.name, sets: step.sets, document: JSON.stringify(doc) });
  }
  // The same steps on documents read back from the database: their keys come
  // back in jsonb order, which changes the hash (see PORTING_NOTES.md).
  const fromDatabase = [];
  let stored = jsonbText(created);
  for (const step of chainSteps) {
    const loaded = JSON.parse(stored);
    const next = shared.bumpVersion(loaded, d => applySets(d, step.sets));
    fromDatabase.push({ name: step.name, sets: step.sets, stored, document: JSON.stringify(next) });
    stored = jsonbText(next);
  }
  // POST /designs/:id/reorder: copy a stored version, renumber it, hash again.
  const snapshot = JSON.parse(stored);
  const restored = shared.bumpVersion(snapshot, () => {});
  restored.version = 9;
  restored.versionHash = shared.stampHash(restored);
  return {
    args: JSON.stringify(args),
    created: JSON.stringify(created),
    chain,
    fromDatabase,
    reorder: { stored, version: 9, document: JSON.stringify(restored) },
  };
});

write("shared_design.json", { cases: designCases });

// ---------------------------------------------------------------- barcode ---

const checksumInputs = [
  "890123456789", "000000000000", "400638133393", "036000291452",
  "89012345678 ", "8901234567 9", "\t90123456789", " 90123456789", "　90123456789", "᠎90123456789",
  "89012345678", "8901234567890123", "89012345678a", "８90123456789", "😀0123456789", "", "-90123456789",
];
const validInputs = [
  "8901234567890", "8901234567891", "8901234567890\n", "890123456789", "89012345678901", "", "８901234567890",
  "4006381333931", "0036000291452",
];
const upcaInputs = ["036000291452", "03600029145", "abc", "0360002914520", "03600029145\n"];
const magnifications = [0.8, 0.85, 0.9, 1, 1.005, 1.1, 1.115, 1.2, 1.5, 1.85, 2, 0, -1, 1.3405, 0.1 + 0.2];
const specs = [
  { symbology: "EAN13", value: "8901234567890", heightMm: 12, magnification: 1 },
  { symbology: "EAN13", value: "8901234567891", heightMm: 8, magnification: 0.5 },
  { symbology: "EAN13", value: "8901234567890", heightMm: 10, magnification: 0.8 },
  { symbology: "EAN13", value: "8901234567890", heightMm: 9.99, magnification: 2.0 },
  { symbology: "EAN13", value: "8901234567890", heightMm: 12, magnification: 2.01 },
  { symbology: "UPCA", value: "036000291452", heightMm: 12, magnification: 1 },
  { symbology: "UPCA", value: "036000291453", heightMm: 12, magnification: 1 },
  { symbology: "UPCA", value: "03600029145", heightMm: 12, magnification: 1 },
  { symbology: "QR", value: "https://example.com", heightMm: 8, magnification: 1 },
  { symbology: "QR", value: "x", heightMm: 10, magnification: 5 },
  { symbology: "GS128", value: "anything", heightMm: 1, magnification: 9 },
  { symbology: "foo", value: "", heightMm: 1, magnification: 9 },
];

write("shared_barcode.json", {
  ean13Checksum: checksumInputs.map(input => ({ input, ...outcome(() => shared.ean13Checksum(input)) })),
  isValidEan13: validInputs.map(input => ({ input, ...outcome(() => shared.isValidEan13(input)) })),
  upcaToEan13: upcaInputs.map(input => ({ input, ...outcome(() => shared.upcaToEan13(input)) })),
  ean13WidthMm: magnifications.map(input => ({ input, result: String(shared.ean13WidthMm(input)) })),
  validateBarcodeSpec: specs.map(spec => ({ spec, ...outcome(() => shared.validateBarcodeSpec(spec)) })),
});

// ----------------------------------------------------- schema and constants ---

const validBrief = {
  productName: "Ashwagandha Gummies 60ct", category: "supplement", dimensions: { lMm: 90, wMm: 40, hMm: 150 },
  fragile: false, storage: "ambient", channel: "retail_shelf", targetUnitCostInr: 18, quantityTiers: [100, 500, 1000],
  style: { minimalism: 35, moodChips: ["ayurvedic", "premium"], styleTransferOnly: true }, clarifications: [],
};
const brief = changes => JSON.stringify({ ...validBrief, ...changes });
const without = key => { const b = { ...validBrief }; delete b[key]; return JSON.stringify(b); };

const briefInputs = [
  ["valid", brief({})],
  ["bad category and negative cost", brief({ category: "weapons", targetUnitCostInr: -5 })],
  ["empty product name", brief({ productName: "" })],
  ["120-character name", brief({ productName: "x".repeat(120) })],
  ["121-character name", brief({ productName: "x".repeat(121) })],
  ["60 emoji = 120 UTF-16 units", brief({ productName: "😀".repeat(60) })],
  ["61 emoji = 122 UTF-16 units", brief({ productName: "😀".repeat(61) })],
  ["missing required fields", without("style")],
  ["unexpected property", brief({ colour: "red" })],
  ["prototype names are never 'unexpected'", brief({ constructor: 1, toString: 2, hasOwnProperty: 3, valueOf: 4 })],
  ["__proto__ key", `{"__proto__":1,` + brief({}).slice(1)],
  ["not an object: array", `[]`],
  ["not an object: null", `null`],
  ["not an object: string", `"brief"`],
  ["not an object: number", `5`],
  ["style out of range", brief({ style: { minimalism: 101, moodChips: [1, "a"], styleTransferOnly: "yes", extra: true } })],
  ["fractional minimalism below zero", brief({ style: { minimalism: -0.5, moodChips: [], styleTransferOnly: false } })],
  ["no quantity tiers", brief({ quantityTiers: [] })],
  ["bad quantity tiers", brief({ quantityTiers: [0, "a", 0.5, null] })],
  ["dimensions too small, extra key", brief({ dimensions: { lMm: 4.5, wMm: 3001, hMm: 5, dMm: 1 } })],
  ["dimensions missing a side", brief({ dimensions: { lMm: 10, wMm: 10 } })],
  ["huge numbers", brief({ fillVolumeMl: 1e21, weightG: -0, targetUnitCostInr: 0.5 })],
  ["wrong types", brief({ fragile: "true", storage: 1, channel: null, launchDate: 20260101, freeText: "x".repeat(4001) })],
  ["clarifications must be objects", brief({ clarifications: [1, {}, null, [], "q"] })],
  ["enum is case-sensitive", brief({ category: "Supplement" })],
];

const genericSchemaCases = [
  [{ type: "object", required: ["a"], additionalProperties: false, properties: { a: { type: "number" } } }, [`{}`, `{"a":1,"b":2}`, `{"a":1}`, `{"a":"1"}`]],
  [{ type: "string", enum: ["x", "y"] }, [`"z"`, `"x"`]],
  [{ type: "number", minimum: 0, maximum: 10 }, [`-1`, `11`, `5`, `10.5`, `true`, `"5"`]],
  [{ type: "array", minItems: 2, items: { type: "number" } }, [`[1]`, `["a",2]`, `[1,2]`, `{}`]],
  [{ enum: [1, "1"] }, [`1`, `1.0`, `"1"`, `true`, `null`, `2`]],
  [{ minLength: 2, maxLength: 3 }, [`"a"`, `"abcd"`, `"ab"`, `"😀"`, `"😀😀"`, `5`]],
  [{ type: "object", required: ["toString"], properties: {} }, [`{}`]],
];

const conflictBriefs = [
  ["fill volume too big", brief({ fillVolumeMl: 500 })],
  ["fill volume fits", brief({ fillVolumeMl: 400 })],
  ["rounding x.5 up", brief({ dimensions: { lMm: 10, wMm: 10, hMm: 10.005 }, fillVolumeMl: 1000 })],
  ["fractional fill volume", brief({ dimensions: { lMm: 5, wMm: 5, hMm: 5 }, fillVolumeMl: 0.1 + 0.2 })],
  ["huge fill volume", brief({ fillVolumeMl: 1e21 })],
  ["retail cost below 3", brief({ targetUnitCostInr: 2.5 })],
  ["cost below 3 but not retail", brief({ targetUnitCostInr: 2.5, channel: "export" })],
  ["minimalist cosmetic", brief({ category: "cosmetic", style: { minimalism: 71, moodChips: [], styleTransferOnly: false } })],
  ["all three, capped at three", brief({ category: "cosmetic", fillVolumeMl: 999, targetUnitCostInr: 1, style: { minimalism: 90, moodChips: [], styleTransferOnly: false } })],
  ["null fill volume counts as present", brief({ fillVolumeMl: null })],
  ["no dimensions", without("dimensions")],
];

write("shared_schema.json", {
  briefSchema: JSON.stringify(shared.BRIEF_SCHEMA),
  validateBrief: briefInputs.map(([name, json]) => ({ name, json, result: shared.validateBrief(JSON.parse(json)) })),
  validateAgainstSchema: genericSchemaCases.flatMap(([schema, inputs]) =>
    inputs.map(json => ({ schema, json, issues: shared.validateAgainstSchema(JSON.parse(json), schema) }))),
  detectBriefConflicts: conflictBriefs.map(([name, json]) => ({ name, json, conflicts: shared.detectBriefConflicts(JSON.parse(json)) })),
  constants: JSON.stringify({
    PRODUCT_CATEGORIES: shared.PRODUCT_CATEGORIES, DIELINE_FAMILIES: shared.DIELINE_FAMILIES,
    STORAGE_CONDITIONS: shared.STORAGE_CONDITIONS, SALES_CHANNELS: shared.SALES_CHANNELS,
    SPOT_COLOR_NAMES: shared.SPOT_COLOR_NAMES, SPOT_COLOR_PREVIEW: shared.SPOT_COLOR_PREVIEW,
    MIN_GLUE_TAB_MM: shared.MIN_GLUE_TAB_MM, DEFAULT_BLEED_MM: shared.DEFAULT_BLEED_MM,
    DEFAULT_SAFE_ZONE_MM: shared.DEFAULT_SAFE_ZONE_MM, BARCODE_QUIET_ZONE_MM: shared.BARCODE_QUIET_ZONE_MM,
    MIN_EFFECTIVE_DPI: shared.MIN_EFFECTIVE_DPI, DEFAULT_TAC_LIMIT_PCT: shared.DEFAULT_TAC_LIMIT_PCT,
    QTY_TIERS: shared.QTY_TIERS, MM_PER_INCH: shared.MM_PER_INCH, PT_PER_MM: shared.PT_PER_MM,
    PERFORMANCE_BUDGETS_MS: shared.PERFORMANCE_BUDGETS_MS, EAN13_MAG_MIN: shared.EAN13_MAG_MIN,
    EAN13_MAG_MAX: shared.EAN13_MAG_MAX, QUIET_ZONE_MULT: shared.QUIET_ZONE_MULT,
  }),
});
