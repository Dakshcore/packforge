// Dumps test fixtures from the TypeScript code in packages/marketplace (plus
// commissionInr from packages/collab), so the Python port
// (backend/app/domain/marketplace) is checked against the real thing.
//
//   node backend/tools/dump_marketplace_fixtures.mjs [output folder]
//
// Needs Node 22.18 or newer (it runs the .ts files directly). No npm install:
// packforge_modules.mjs points "@packforge/<name>" at packages/<name>/src.
// Writes backend/tests/fixtures/marketplace_*.json by default. Re-run it after
// any change to packages/marketplace; tests/test_marketplace_fixtures.py
// re-runs it into a temporary folder and fails if the committed files differ.
//
// Inputs are stored as JSON *text*, which each side parses itself: that keeps
// key order and number spelling exactly as written, and lets the text hold
// values a JavaScript literal can't survive JSON.stringify with (1e400 parses
// to Infinity on both sides). Results are stored as JSON.stringify text, or as
// String(number) where NaN must stay distinguishable from null.
//
// What goes in must give the same answer on every Node version that runs the
// TS API: see the notes on NaN scores below.

import "./packforge_modules.mjs";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const mk = await import("@packforge/marketplace");
const { commissionInr } = await import("@packforge/collab");

const outDir = process.argv[2] ?? join(dirname(fileURLToPath(import.meta.url)), "..", "tests", "fixtures");
mkdirSync(outDir, { recursive: true });

function write(name, data) {
  writeFileSync(join(outDir, name), JSON.stringify(data, null, 2) + "\n");
}

// JSON text with spellings JSON.stringify can't produce, written as marker
// strings: "__INF__"/"__NINF__" become 1e400/-1e400 (read as ±Infinity on both
// sides), "__BIG__" becomes 9007199254740993 (2^53 + 1: Python reads it as that
// exact int, JavaScript as 9007199254740992), "__NZERO__" becomes -0.0.
function jsonText(value) {
  return JSON.stringify(value)
    .replaceAll('"__INF__"', "1e400").replaceAll('"__NINF__"', "-1e400")
    .replaceAll('"__BIG__"', "9007199254740993").replaceAll('"__NZERO__"', "-0.0");
}

// Runs fn and records either its result (as JSON text) or the message it threw.
function outcome(fn) {
  try {
    return { result: JSON.stringify(fn()) };
  } catch (e) {
    return { throws: e instanceof Error ? e.message : String(e) };
  }
}

// xorshift32: a fixed seed makes the files reproducible.
let seed = 0x5eed1234;
const next = () => { seed ^= seed << 13; seed >>>= 0; seed ^= seed >>> 17; seed ^= seed << 5; seed >>>= 0; return seed; };
const rnd = () => next() / 4294967296;
const int = (lo, hi) => lo + (next() % (hi - lo + 1));
const pick = arr => arr[next() % arr.length];
const subset = (arr, p) => arr.filter(() => rnd() < p);
const fixed = (x, digits) => Number(x.toFixed(digits));

// ---------------------------------------------------------------- matching ---

const PROCESSES = ["offset", "digital", "flexo", "gravure", "screen", "corrugation"];
const SUBSTRATES = ["SBS", "KRAFT", "CORRUGATED", "RECYCLED_BOARD", "FBB", "MONO_PE"];
const CERTS = ["FSSAI-grade", "ISO-9001", "BRC", "FSC", "GMP"];
const FINISHES = ["foil", "spot-uv", "emboss", "deboss", "lamination"];
const FAMILIES = ["tuck-end", "auto-bottom", "two-piece", "sleeve", "shipper", "tray", "mailer", "pouch"];
const RATINGS = [0, 0, 0, 3.5, 4, 4.2, 4.6, 5, 3.33, 2.75];
const SHEETS = [300, 500, 700, 720, 720.5, 1000, 1020, 1050, 1400, 1650.25];
const MOQS = [100, 500, 1000, 2500, 5000, 10000];

// A point: mostly in India (where the factories are), some anywhere on Earth,
// some exactly on a pole or the date line.
function randomPoint() {
  const r = rnd();
  if (r < 0.7) return { lat: fixed(8 + rnd() * 27, int(2, 6)), lng: fixed(68 + rnd() * 29, int(2, 6)) };
  if (r < 0.95) return { lat: fixed(rnd() * 180 - 90, int(0, 8)), lng: fixed(rnd() * 360 - 180, int(0, 8)) };
  return { lat: pick([90, -90, 0, 45]), lng: pick([180, -180, 0, 179.999999]) };
}

function makeFactory(i) {
  const p = randomPoint();
  const f = {
    id: "fac-" + String(i).padStart(3, "0"),
    legalName: "Factory " + i + (i % 7 === 0 ? " Pvt Ltd" : ""),
    gstin: "07AAECC1234E1Z5",
    udyamReg: "UDYAM-DL-09-0012345",
    location: { lat: p.lat, lng: p.lng, city: "City " + (i % 13), state: "State " + (i % 5) },
    processes: subset(PROCESSES, 0.4),
    substrates: subset(SUBSTRATES, 0.5),
    maxSheetSizeMm: { w: pick(SHEETS), h: pick(SHEETS) },
    minQty: pick(MOQS),
    certifications: subset(CERTS, 0.4),
    finishes: subset(FINISHES, 0.4),
    leadTimeDays: int(3, 30),
    rating: pick(RATINGS),
    capacityPerMonth: int(1, 100) * 10000,
    dielineFamilies: subset(FAMILIES, 0.4),
    onboardingSource: pick(["self", "csv_import", "partner_api"]),
    status: rnd() < 0.85 ? "verified" : pick(["pending", "suspended"]),
  };
  if (rnd() < 0.5) f.description = "Line " + i;
  return f;
}

function makeRequest() {
  const req = {
    process: pick(PROCESSES), substrate: pick(SUBSTRATES),
    sheetW: pick(SHEETS), sheetH: pick(SHEETS), qty: pick([100, 499, 500, 1000, 5000, 20000]),
    // Sometimes the same finish twice: TS counts it twice.
    finishes: rnd() < 0.1 ? ["foil", "foil", "emboss"] : subset(FINISHES, 0.3),
    certificationsRequired: subset(CERTS, 0.25),
    dielineFamily: pick(FAMILIES),
  };
  if (rnd() < 0.6) req.near = { ...randomPoint(), radiusKm: pick([1, 50, 300, 500, 1000, 5000, 20000]) };
  return req;
}

const POOL = Array.from({ length: 200 }, (_, i) => makeFactory(i));
const poolJson = JSON.stringify(POOL);

// The factories of one case: either JSON text, or positions in the pool (to
// keep the file small) with, optionally, the entries whose latitude becomes
// Infinity. Every entry is its own object, even when the pool index repeats.
function buildFactories(spec) {
  if (spec.json !== undefined) return JSON.parse(spec.json);
  const pool = JSON.parse(poolJson);
  return spec.pool.map((i, position) => {
    const f = { ...pool[i] };
    if ((spec.infiniteLat ?? []).includes(position)) f.location = { ...f.location, lat: Infinity };
    return f;
  });
}

// Runs the match the way POST /match does and records, for each result in
// order: [position in the input list, String(score), eligible, reasons,
// disqualifications]. `full` also keeps the whole response body (key order,
// explanations), only for short lists to keep the file small.
function matchCase(name, requestJson, spec, full) {
  const req = JSON.parse(requestJson);
  const factories = buildFactories(spec);
  const res = mk.matchFactories(req, factories).map(m => ({ ...m, explanation: mk.explainMatch(m) }));
  return {
    name,
    request: requestJson,
    ...spec,
    results: JSON.stringify(res.map(m => [
      factories.indexOf(m.factory), String(m.score), m.eligible, m.reasons, m.disqualifications,
    ])),
    ...(full ? { response: JSON.stringify(res) } : {}),
  };
}

const randomIndexes = size => Array.from({ length: size }, () => int(0, POOL.length - 1));
const matchCases = [];

// The TS unit tests' requests, against the verified seed factories.
const verifiedSeeds = { json: JSON.stringify(mk.SEED_FACTORIES.map(f => mk.adminVerify(f, "admin", true))) };
matchCases.push(matchCase("TS test: offset near Delhi", JSON.stringify({ process: "offset", substrate: "SBS", sheetW: 700, sheetH: 500, qty: 5000, finishes: ["foil"], certificationsRequired: ["FSSAI-grade"], dielineFamily: "tuck-end", near: { lat: 28.7, lng: 77.1, radiusKm: 500 } }), verifiedSeeds, true));
matchCases.push(matchCase("TS test: nothing fits", JSON.stringify({ process: "gravure", substrate: "MONO_PE", sheetW: 800, sheetH: 600, qty: 100, finishes: [], certificationsRequired: [], dielineFamily: "pouch" }), verifiedSeeds, true));
matchCases.push(matchCase("unverified seeds", JSON.stringify({ process: "flexo", substrate: "KRAFT", sheetW: 1000, sheetH: 1000, qty: 1000, finishes: ["spot-uv"], certificationsRequired: ["BRC"], dielineFamily: "shipper" }), { json: JSON.stringify(mk.SEED_FACTORIES) }, true));
matchCases.push(matchCase("no factories", JSON.stringify(makeRequest()), { pool: [] }, true));

// Random requests against random lists, short to long. Up to 63 entries the
// whole list is one sorting run; longer lists exercise the merge steps.
const SIZES = [1, 2, 3, 5, 7, 8, 9, 12, 20, 40, 63];
for (let c = 0; c < 120; c++) {
  const size = pick(SIZES);
  matchCases.push(matchCase("random " + c, JSON.stringify(makeRequest()), { pool: randomIndexes(size) }, size <= 5));
}
for (const size of [64, 65, 100, 200]) {
  matchCases.push(matchCase("long list " + size, JSON.stringify(makeRequest()), { pool: randomIndexes(size) }, false));
}
// No `near`: every factory gets geoFit 0.5, so scores tie a lot and the
// stable sort decides the order.
for (const size of [8, 30, 120]) {
  const req = makeRequest(); delete req.near;
  matchCases.push(matchCase("many ties " + size, JSON.stringify(req), { pool: randomIndexes(size) }, false));
}

// Numbers as the database or a request may spell them.
matchCases.push(matchCase(
  "whole-number floats print without .0",
  `{"process":"offset","substrate":"SBS","sheetW":700.0,"sheetH":500,"qty":5000,"finishes":[],"certificationsRequired":[],"dielineFamily":"tuck-end","near":{"lat":28.0,"lng":77.0,"radiusKm":500.0}}`,
  { json: `[{"id":"f","legalName":"L","gstin":"g","udyamReg":"u","location":{"lat":28.61,"lng":77.21,"city":"c","state":"s"},"processes":["offset"],"substrates":["SBS"],"maxSheetSizeMm":{"w":720.0,"h":1020.0},"minQty":500,"certifications":[],"finishes":[],"leadTimeDays":12,"rating":4.0,"capacityPerMonth":400000,"dielineFamilies":["tuck-end"],"onboardingSource":"self","status":"verified"}]` },
  true,
));
const oneFactory = { json: JSON.stringify([{ ...POOL[0], status: "verified", location: { ...POOL[0].location, lat: 28.61, lng: 77.21 } }]) };
const nearRequest = near => jsonText({ process: "offset", substrate: "SBS", sheetW: 700, sheetH: 500, qty: 5000, finishes: [], certificationsRequired: [], dielineFamily: "tuck-end", near });
for (const [name, near] of [
  ["integers beyond 2^53 are read as doubles", { lat: "__BIG__", lng: 77, radiusKm: 500 }],
  ["latitude beyond 90 (not validated by the API)", { lat: 100, lng: 77, radiusKm: 500 }],
  ["huge latitude", { lat: 1e300, lng: -1e300, radiusKm: 500 }],
  ["infinite latitude: NaN distance", { lat: "__INF__", lng: 77, radiusKm: 500 }],
  ["infinite longitude: NaN distance", { lat: 28, lng: "__NINF__", radiusKm: 500 }],
  ["infinite radius", { lat: 28, lng: 77, radiusKm: "__INF__" }],
  ["tiny radius: geoFit clamps at 0", { lat: 28, lng: 77, radiusKm: 1e-9 }],
  ["zero radius (the API refuses it, the domain does not)", { lat: 28, lng: 77, radiusKm: 0 }],
  ["zero radius at zero distance: 0/0", { lat: 28.61, lng: 77.21, radiusKm: 0 }],
  ["negative radius", { lat: 28, lng: 77, radiusKm: -300 }],
  ["antipode of the factory", { lat: -28.61, lng: -102.79, radiusKm: 20000 }],
  ["same point", { lat: 28.61, lng: 77.21, radiusKm: 1 }],
]) {
  matchCases.push(matchCase(name, nearRequest(near), oneFactory, true));
}
// Every score NaN: the comparator always says "equal", so the input order stays.
matchCases.push(matchCase("all scores NaN keep their order", nearRequest({ lat: "__INF__", lng: 0, radiusKm: 100 }), { pool: [5, 3, 9, 1, 7, 2] }, false));

// Some scores NaN, some not (factories at latitude Infinity). The comparator is
// then inconsistent and the order depends on the sorting algorithm's exact
// comparisons. Node 22 (the TS API's runtime), Node 26 and CPython 3.12 agree
// for 8 to 63 entries, so only those sizes are recorded; PORTING_NOTES.md says
// where they disagree.
for (const size of [8, 9, 12, 20, 40, 63]) {
  for (const share of [0.15, 0.5]) {
    const indexes = randomIndexes(size);
    const infiniteLat = indexes.flatMap((_, position) => (rnd() < share ? [position] : []));
    const req = makeRequest();
    req.near = { lat: 20, lng: 78, radiusKm: 2000 };
    matchCases.push(matchCase(`mixed NaN scores, ${size} entries, ${share * 100}% NaN`, JSON.stringify(req), { pool: indexes, infiniteLat }, false));
  }
}

// haversineKm on its own: random pairs, plus edge cases as JSON text.
const haversinePairs = [];
for (let i = 0; i < 1500; i++) {
  const json = JSON.stringify([randomPoint(), randomPoint()]);
  const [a, b] = JSON.parse(json);
  haversinePairs.push({ pair: json, km: String(mk.haversineKm(a, b)) });
}
for (const pair of [
  [mk.SEED_FACTORIES[0].location, mk.SEED_FACTORIES[1].location],
  [{ lat: 0, lng: 0 }, { lat: 0, lng: 180 }],
  [{ lat: 0, lng: 0 }, { lat: 0, lng: -180 }],
  [{ lat: 90, lng: 0 }, { lat: -90, lng: 0 }],
  [{ lat: 90, lng: 0 }, { lat: 90, lng: 123 }],
  [{ lat: 28.61, lng: 77.21 }, { lat: -28.61, lng: -102.79 }],
  [{ lat: 0, lng: -179.9 }, { lat: 0, lng: 179.9 }],
  [{ lat: -0, lng: -0 }, { lat: 0, lng: 0 }],
  [{ lat: 100, lng: 0 }, { lat: 80, lng: 180 }],
  [{ lat: 1e300, lng: 0 }, { lat: 0, lng: 0 }],
  [{ lat: "__BIG__", lng: 0 }, { lat: 9007199254740992, lng: 0 }],
  [{ lat: "__INF__", lng: 0 }, { lat: 0, lng: 0 }],
  [{ lat: 0, lng: "__NINF__" }, { lat: 0, lng: 0 }],
  [{ lat: 1e-300, lng: 5e-324 }, { lat: 0, lng: 0 }],
]) {
  const json = jsonText(pair);
  const [a, b] = JSON.parse(json);
  haversinePairs.push({ pair: json, km: String(mk.haversineKm(a, b)) });
}

write("marketplace_matching.json", { pool: poolJson, haversine: haversinePairs, match: matchCases });

// ---------------------------------------------------------- verification ---

const gstins = [
  "07AAECC1234E1Z5", "24AACCS5678F1Z2", "07aaecc1234e1z5", "07AAECC1234E1Z", "07AAECC1234E1Z55", "07AAECC1234E1X5",
  "7AAECC1234E1Z5", "07AAECC1234E1Z5\n", " 07AAECC1234E1Z5", "０7AAECC1234E1Z5", "07ÀAECC1234E1Z5", "99ZZZZZ9999ZZZZ",
  "", "BAD",
];
const udyams = [
  "UDYAM-DL-09-0012345", "UDYAM-GJ-01-0076543", "udyam-DL-09-0012345", "UDYAM-DL-9-0012345", "UDYAM-DL-09-001234",
  "UDYAM-DL-09-00123456", "UDYAM-DL-09-0012345\n", "UDYAM-D1-09-0012345", "", "XYZ",
];
const base = mk.SEED_FACTORIES[0];
const verifyFactories = [
  ["seed 0", base],
  ["seed 1", mk.SEED_FACTORIES[1]],
  ["already verified", { ...base, status: "verified" }],
  ["suspended", { ...base, status: "suspended" }],
  ["bad GSTIN", { ...base, gstin: "BAD" }],
  ["bad Udyam", { ...base, udyamReg: "XYZ" }],
  ["both bad", { ...base, gstin: "07AAECC1234E1Z5\n", udyamReg: "" }],
  ["no description (API order)", (() => { const f = { ...base }; delete f.description; return f; })()],
];

write("marketplace_verification.json", {
  constants: JSON.stringify({ MILESTONE_ORDER: mk.MILESTONE_ORDER, GSTIN_RE: mk.GSTIN_RE.source, UDYAM_RE: mk.UDYAM_RE.source }),
  seed: JSON.stringify(mk.SEED_FACTORIES),
  validateRegistration: gstins.flatMap(gstin => udyams.map(udyamReg => ({
    gstin, udyamReg, errors: mk.validateRegistration({ gstin, udyamReg }),
  }))),
  adminVerify: verifyFactories.flatMap(([name, f]) => [true, false].map(docsChecked => ({
    name, args: JSON.stringify([f, "admin-1", docsChecked]), ...outcome(() => mk.adminVerify(f, "admin-1", docsChecked)),
  }))),
});

// -------------------------------------------------------------- workflow ---

// Every state of each machine, plus one the TS types don't allow ("bogus"),
// as a row read from the database could hold any text.
const RFQ_STATUSES = ["draft", "invited", "quoting", "awarded", "closed", "bogus"];
const QUOTE_STATUSES = ["submitted", "accepted", "rejected", "withdrawn", "bogus"];
const SAMPLE_STATUSES = ["requested", "shipped", "delivered", "reviewed", "bogus"];
const ESCROW_STATUSES = ["none", "funded", "released", "refunded", "bogus"];
const M = mk.MILESTONE_ORDER;

// Two key orders: the API's toRfq() puts targetUnitPriceInr last (and leaves
// it out when null); the TS unit tests write it fourth, as the interface does.
const rfqShapes = {
  api: (status, invited) => ({ id: "ckrfq000000000000000000001", designVersionHash: "abc12345", qty: 5000, deadlineIso: "2027-01-31", questions: ["Delta-E < 2?"], invitedFactoryIds: invited, status, targetUnitPriceInr: 18.5 }),
  apiNoTarget: (status, invited) => ({ id: "ckrfq000000000000000000002", designVersionHash: "0a1b2c3d", qty: 2000, deadlineIso: "2027-02-01", questions: [], invitedFactoryIds: invited, status }),
  literal: (status, invited) => ({ id: "rfq1", designVersionHash: "abc12345", qty: 5000, targetUnitPriceInr: 18, deadlineIso: "2027-01-31", questions: [], invitedFactoryIds: invited, status }),
};
const quoteOf = (status, factoryId) => ({ id: "ckquote00000000000000000001", rfqId: "ckrfq000000000000000000001", factoryId, unitPriceInr: 12.5, toolingCostInr: 4500, leadTimeDays: 12, sampleCostInr: 500, terms: "50% advance", status });
const orderOf = (escrowStatus, milestonesCompleted) => ({ id: "ckorder00000000000000000001", quoteId: "ckquote00000000000000000001", designVersionHash: "abc12345", qty: 5000, escrowStatus, milestonesCompleted });

const workflow = [];
function add(fn, args) {
  const text = jsonText(args);
  workflow.push({ fn, args: text, ...outcome(() => mk[fn](...JSON.parse(text))) });
}

for (const shape of Object.values(rfqShapes)) {
  for (const status of RFQ_STATUSES) {
    for (const invited of [[], ["f1", "f2"]]) {
      for (const ids of [[], ["f1"], ["f3"], ["f2", "f3", "f2", "f1"]]) add("inviteFactories", [shape(status, invited), ids]);
    }
  }
}

// What the API passes: {id: "new", rfqId, ...body}; zod puts the body in schema order.
const draft = (factoryId, unitPriceInr) => ({ id: "new", rfqId: "ckrfq000000000000000000001", factoryId, unitPriceInr, toolingCostInr: 4500, leadTimeDays: 12, sampleCostInr: 500, terms: "" });
for (const status of RFQ_STATUSES) {
  for (const factoryId of ["f1", "outsider"]) {
    for (const price of [14.5, 1e-9, 0, "__NZERO__", -1, "__INF__", "__NINF__"]) add("submitQuote", [rfqShapes.api(status, ["f1", "f2"]), draft(factoryId, price)]);
  }
}
// A draft that already carries a status (the TS test re-submits a quote): the key keeps its place.
add("submitQuote", [rfqShapes.literal("invited", ["fac-delhi-offset"]), { ...quoteOf("withdrawn", "fac-delhi-offset"), id: "q2" }]);
add("submitQuote", [rfqShapes.literal("invited", ["fac-delhi-offset"]), { ...quoteOf("submitted", "outsider"), id: "q2" }]);

for (const shape of Object.values(rfqShapes)) {
  for (const rfqStatus of RFQ_STATUSES) {
    for (const quoteStatus of QUOTE_STATUSES) {
      for (const factoryId of ["f2", "outsider"]) add("awardQuote", [shape(rfqStatus, ["f1", "f2"]), quoteOf(quoteStatus, factoryId)]);
    }
  }
}

for (const escrow of ESCROW_STATUSES) add("fundEscrow", [orderOf(escrow, [])]);
add("fundEscrow", [orderOf("none", M.slice(0, 3))]);

const milestoneLists = [
  ...Array.from({ length: M.length + 1 }, (_, k) => M.slice(0, k)),
  ["printing"],
  ["artwork-approved", "printing"],
  ["x", "x", "x", "x", "x", "x", "x"],
  [...M, "extra"],
];
for (const done of milestoneLists) {
  for (const m of [...M, "shipped", "", "Printing"]) add("advanceMilestone", [orderOf("funded", done), m]);
}
for (const escrow of ESCROW_STATUSES) add("advanceMilestone", [orderOf(escrow, []), "artwork-approved"]);

const releaseLists = [
  ...milestoneLists,
  ["dispatched"],
  ["a", "b", "c", "d", "e", "dispatched"],
  [...M.slice(0, 5), "qc", "dispatched"],
];
for (const escrow of ESCROW_STATUSES) {
  for (const done of releaseLists) add("releaseEscrow", [orderOf(escrow, done)]);
}

// JavaScript's trim() and Python's strip() disagree on several of these.
const ADDRESSES = [
  "12, Kirti Nagar, Delhi", "", " ", "\t\n\r\v\f", " ", "﻿", "  ", "　", " ", " ",
  "​", "\u001c", "\u001f", "\u0085", "᠎", "  x  ", "😀",
];
for (const status of QUOTE_STATUSES) {
  for (const address of status === "submitted" ? ADDRESSES : ["12, Kirti Nagar, Delhi", ""]) add("requestSample", [quoteOf(status, "f1"), address]);
}

const sampleOf = (status, trackingCode) => ({ id: "cksample0000000000000000001", quoteId: "ckquote00000000000000000001", address: "12, Kirti Nagar", status, ...(trackingCode ? { trackingCode } : {}) });
// The domain type's order (trackingCode before status), as a literal might have it.
const sampleLiteral = status => ({ id: "smp-q9", quoteId: "q9", address: "12, Kirti Nagar", trackingCode: "OLD-1", status });
for (const status of SAMPLE_STATUSES) {
  for (const sample of [sampleOf(status), sampleOf(status, "DTDC-9"), sampleLiteral(status)]) {
    for (const code of ["BLUEDART-12345", ""]) add("shipSample", [sample, code]);
    add("deliverSample", [sample]);
  }
}

const commission = [];
for (const args of [
  [14.5, 5000], [12.5, 2000], [10, 100, 25], [10, 100, -1], [10, 100, 20], [10, 100, 0], [10, 100, 20.000001],
  [10, 100, -1e-9], [0.5, 1], [0.5, 1, 5], [0.1, 3], [0.3, 5], [-0.1, 1], [1.005, 1000], [0.01, 1],
  [0.0001, 1], [123.456, 789, 7.5], [1e200, 1e200], ["__BIG__", 1], [3, 3002399751580331],
  ["__INF__", 1], [2, 3, "__INF__"],
]) {
  const text = jsonText(args);
  const parsed = JSON.parse(text);
  // Recorded with String() so NaN, Infinity and -0 stay visible.
  try {
    commission.push({ args: text, result: String(commissionInr(...parsed)) });
  } catch (e) {
    commission.push({ args: text, throws: e.message });
  }
}

write("marketplace_workflow.json", { cases: workflow, commissionInr: commission });
