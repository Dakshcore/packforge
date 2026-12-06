// Runs the TypeScript dieline engine on a few thousand generated inputs and
// writes what it returns, so tests/test_dielines.py can check that the Python
// port (backend/app/engine/dielines) gives exactly the same answers.
//
//   node backend/tools/dump_dieline_corpus.mjs [output folder]
//
// Needs Node 22.18 or newer (runs packages/dielines/src/*.ts directly).
// Writes backend/tests/fixtures/dieline_corpus.json by default. Re-run it
// whenever packages/dielines changes; tests/test_dielines.py fails while the
// committed file is out of date.
//
// The inputs come from a seeded random generator, so every run writes the
// same file. They aim at the places a port goes wrong: values whose last
// decimal sits on a rounding tie, tiny and huge values (overflow to Infinity,
// numbers printed in e-notation), optional params that are 0, negative or
// null, and every way a required param can be refused. Only + - * / are used
// to make the inputs, never Math.pow or Math.random, which could change
// between Node versions.
//
// Each output is stored as the first 16 hex digits of its SHA-256 (the whole
// SVGs and PDFs would make the file ~50 MB). To see an actual difference, run
// the TS function on the case's input and diff it against the Python output.
// Numbers that are not finite are written as the strings "Infinity", "NaN".

import "./packforge_modules.mjs";
import { createHash } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const dielines = await import("@packforge/dielines");
const cost = await import("@packforge/cost");

const outDir = process.argv[2] ?? join(dirname(fileURLToPath(import.meta.url)), "..", "tests", "fixtures");
mkdirSync(outDir, { recursive: true });

// ----------------------------------------------------------------- random ---

// mulberry32: a small seeded generator. Integer arithmetic only, so it gives
// the same sequence on every JavaScript engine.
let seed = 20261206;
function rand() {
  seed = (seed + 0x6d2b79f5) | 0;
  let t = seed;
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
const pick = list => list[Math.floor(rand() * list.length)];
const int = (lo, hi) => lo + Math.floor(rand() * (hi - lo + 1));

const MAGNITUDES = [1e3, 1e5, 1e7, 1e9, 1e12, 1e15, 1e18, 1e20, 1e21, 1e22, 1e50, 1e100, 1e200, 1e300, 1e305, 1e306, 1e307, 1e308];

// A positive size in mm, from one of several families.
function size() {
  switch (pick(["int", "int", "int", "dec", "dec", "tie", "tie", "tiny", "huge", "edge"])) {
    case "int": return int(1, 800);
    case "dec": return Number((rand() * 800).toFixed(int(1, 4)));
    // ddd.dd5: the rounding tie of round2 and f2, decided by the float's binary error.
    case "tie": return Number((int(0, 600) + int(0, 99) / 100 + 0.005).toFixed(3));
    case "tiny": return Number((rand() * 2).toFixed(int(1, 6))) || 0.001;
    case "huge": return Number((1 + rand() * 9).toFixed(int(0, 3))) * pick(MAGNITUDES);
    case "edge": return pick([5e-324, 1e-7, 0.004, 0.005, 0.006, 0.015, 0.125, 0.5, 1, 2.675, 1.005, 999.995, 9007199254740992, 9007199254740994, 1.7976931348623157e308]);
  }
}

// A value for an optional param: usually a sensible size, sometimes 0, a
// negative, null (falls back to the default) or something extreme.
function optional() {
  switch (pick(["size", "size", "size", "zero", "neg", "null", "small"])) {
    case "size": return size();
    case "zero": return pick([0, -0]);
    case "neg": return -size();
    case "null": return null;
    case "small": return Number((rand() * 20).toFixed(int(0, 3)));
  }
}

// Something a required param must refuse (or a borderline value it accepts).
function badRequired() {
  return pick([undefined, null, 0, -0, -1, -0.001, "90", "", true, false, [], {}, [90], 5e-324]);
}

const OPTIONAL = {
  STE: ["boardThickness", "tuckDepth", "dustFlapDepth", "glueTabWidth"],
  RTE: ["boardThickness", "tuckDepth", "dustFlapDepth", "glueTabWidth"],
  AUTO_BOTTOM: ["boardThickness", "tuckDepth", "dustFlapDepth", "glueTabWidth"],
  MAILER: ["tuckFraction", "lidClearance"],
  RSC: ["jointWidth", "flapDepth"],
  TRAY: [],
  TWO_PIECE: ["lidWallFraction", "clearance"],
  SLEEVE: ["overlap"],
  POUCH: ["sealBand"],
  LABEL: ["wrapWidth", "diameter", "overlap"],
};

const TITLES = ["packforge-ckx1q2w3e0000abcd1234efgh-0a1b2c3d", "Proof", "a (b) \\c", "Café 中文 😀", ""];
const ORDER_NAMES = [null, null, "demo-order", "", "PF/2026,12"];

function shuffled(entries) {
  const out = entries.slice();
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

function makeInput() {
  const roll = rand();
  if (roll > 0.97) {
    // Codes that are not templates, including the names every object inherits.
    const code = pick(["NOPE", "ste", "", " STE", "constructor", "__proto__", "toString", "valueOf",
      "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString",
      "__defineGetter__", "__defineSetter__", "__lookupGetter__", "__lookupSetter__"]);
    return { templateCode: code, params: { L: 90, W: 40, H: 150 } };
  }
  const code = pick(Object.keys(dielines.REGISTRY));
  const params = {};
  if (roll < 0.4) {
    // A box someone would actually order: everyday sizes, few overrides.
    for (const r of dielines.REGISTRY[code].required) params[r] = pick([int(20, 400), Number((20 + rand() * 380).toFixed(int(1, 2)))]);
    for (const k of OPTIONAL[code]) if (rand() < 0.2) params[k] = Number((rand() * 40).toFixed(int(0, 2)));
    if (code === "LABEL") params[pick(["wrapWidth", "diameter"])] = int(20, 400);
    return { templateCode: code, params: Object.fromEntries(shuffled(Object.entries(params))) };
  }
  for (const r of dielines.REGISTRY[code].required) {
    const v = rand() < 0.04 ? badRequired() : size();
    if (v !== undefined) params[r] = v;
  }
  for (const k of OPTIONAL[code]) if (rand() < 0.45) params[k] = optional();
  if (code === "LABEL" && rand() < 0.6) params[pick(["wrapWidth", "diameter"])] = size();
  if (rand() < 0.05) params[pick(["extra", "2", "__proto__", "L"])] = size();
  return { templateCode: code, params: Object.fromEntries(shuffled(Object.entries(params))) };
}

// ----------------------------------------------------------------- output ---

const num = v => (Number.isFinite(v) ? v : String(v));
const digest = data => createHash("sha256").update(data).digest("hex").slice(0, 16);
const messageOf = e => (e instanceof Error ? e.message : String(e));

function run(input, title, orderName) {
  // Through JSON, as the API's params arrive: undefined values disappear.
  const { templateCode, params } = JSON.parse(JSON.stringify(input));
  let inst;
  try {
    inst = dielines.instantiate(templateCode, params);
  } catch (e) {
    return { throws: messageOf(e) };
  }
  const g = inst.graph;
  const sb = dielines.sheetBounds(g);
  return {
    graph: digest(JSON.stringify(g)),
    graphHash: dielines.graphHash(g),
    // The rules for reading the file; the digest also covers the messages.
    rules: inst.issues.map(i => i.rule),
    issues: digest(JSON.stringify(inst.issues)),
    sheetBounds: [sb.minX, sb.minY, sb.maxX, sb.maxY].map(num),
    panelAreas: digest(JSON.stringify(g.panels.map(p => [p.id, num(Math.abs(dielines.polygonArea(p.polygon)))]))),
    printedAreaMm2: num(cost.printedAreaMm2(g)),
    svg: digest(dielines.toSvg(g)),
    dxf: digest(dielines.toDxf(g)),
    cf2: digest(dielines.toCf2(g, orderName ?? undefined)),
    pdf: digest(dielines.toProofPdf(g, title)),
  };
}

const COUNT = 3000;
const cases = [];
for (let i = 0; i < COUNT; i++) {
  const input = makeInput();
  const title = pick(TITLES);
  const orderName = pick(ORDER_NAMES);
  cases.push({ input: JSON.stringify(input), title, orderName, ...run(input, title, orderName) });
}

writeFileSync(
  join(outDir, "dieline_corpus.json"),
  "{\n\"cases\": [\n" + cases.map(c => JSON.stringify(c)).join(",\n") + "\n]\n}\n",
);
