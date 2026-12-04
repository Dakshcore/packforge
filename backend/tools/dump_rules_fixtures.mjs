// Dumps test fixtures from the TypeScript code in packages/rules, so the
// Python port (backend/app/domain/rules) is checked against the real thing.
//
//   node backend/tools/dump_rules_fixtures.mjs [output folder]
//
// Needs Node 22.18 or newer (it runs the .ts files directly). No npm install:
// packforge_modules.mjs points "@packforge/*" imports at packages/*/src.
// Writes backend/tests/fixtures/rules_*.json by default.
//
// Re-run it whenever packages/rules (or packages/shared's barcode code)
// changes. tests/test_rules_fixtures.py re-runs it into a temporary folder and
// fails if the committed files differ.
//
// Inputs and results are stored as JSON *text*: the key order of the results
// is part of the API's responses, and text keeps it. JSON has no NaN,
// Infinity or -0, so `encode` writes those as {"$num": "NaN"} and so on;
// the Python tests encode their results the same way and compare the text.

import "./packforge_modules.mjs";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const rules = await import("@packforge/rules");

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

// ----------------------------------------------------------------- inputs ---

const text = (id, role, value, fontSizeMm = 2, panelAreaMm2 = 13500) => ({ id, role, text: value, fontSizeMm, panelAreaMm2 });

// The compliant food pack from packages/rules/test/compliance.test.ts.
const BASE = {
  jurisdiction: "IN", category: "food", channel: "retail_shelf",
  texts: [
    text("t1", "net-quantity", "Net Qty: 100 g"),
    text("t2", "mrp", "MRP Rs. 299 incl. of all taxes"),
    text("t3", "manufacturer", "Mfd by ACME Foods"),
    text("t4", "consumer-care", "care@acme.in"),
    text("t5", "country-of-origin", "Country of Origin: India"),
    text("t6", "fssai-license", "FSSAI Lic. No. 10012345678901"),
    text("t7", "veg-mark", "[Veg]"),
    text("t8", "ingredients", "Ingredients: ..."),
  ],
  barcode: { symbology: "EAN13", value: "8901234567890", heightMm: 12, magnification: 1 },
  substrate: "SBS", hasNutritionPanel: true,
};

// EPR and barcode rules only read the substrate and the barcode: a smaller input keeps the file short.
const MINI = { jurisdiction: "IN", category: "food", channel: "retail_shelf", texts: [], barcode: BASE.barcode, substrate: "SBS" };

const withRole = (role, value, extra = {}) => ({
  ...BASE, ...extra, texts: BASE.texts.map(t => (t.role === role ? { ...t, text: value } : t)),
});
const without = (...roles) => ({ ...BASE, texts: BASE.texts.filter(t => !roles.includes(t.role)) });
const omit = (obj, key) => { const copy = { ...obj }; delete copy[key]; return copy; };

// Each case: [name, input object]. Stored as JSON text with its outcome.
function cases(fn, list) {
  return list.map(([name, input]) => ({ name, input: JSON.stringify(input), ...outcome(() => fn(input)) }));
}

// -------------------------------------------------------- legal metrology ---

// Every UTF-16 code unit JavaScript's trim() removes (the Python port lists them).
const trimmed = [];
for (let unit = 0; unit <= 0xffff; unit++) {
  if ((String.fromCharCode(unit) + "x").trim() === "x") trimmed.push(unit);
}

const areas = [
  0, -0, -5, -50000, 1, 9999, 9999.999, 9999.999999999998, 10000, 10000.000000000002, 13500, 24999, 25000,
  49999.99, 50000, 99999, 100000, 1e12, 5e-324, Infinity, -Infinity, NaN,
];

// Escapes in the brace form (\u{a0}) so invisible characters stay visible here.
const mrpTexts = [
  "MRP Rs. 299", "mrp 10", "Mrp", "mRp: 5", "  MRP 10  ", "\tMRP", "\nMRP", "\u{a0}MRP", "\u{3000}MRP", "\u{2028}MRP",
  "\u{feff}MRP", "\u{85}MRP", "\u{1c}MRP", "\u{1f}MRP", "\u{180e}MRP", "\u{200b}MRP", "Rs. 299 MRP", "M.R.P. 10",
  "\u{ff2d}\u{ff32}\u{ff30} 10", "MR P", "MRPx", "MRp", "", "   ", "MR", "\u{1d40c}RP", "\u{d800}MRP",
];
// The same digits in other scripts: JavaScript's \d does not match them, Python's would.
const digitsFrom = zero => text => text.replace(/[0-9]/g, d => String.fromCodePoint(zero + Number(d)));
const devanagari = digitsFrom(0x966), fullwidth = digitsFrom(0xff10), arabicIndic = digitsFrom(0x660);
const netQtyTexts = [
  "Net Qty: 100 g", "hundred grams", "0", arabicIndic("100 g"), devanagari("100 g"), fullwidth("100 g"),
  "\u{b2}", "", "Net Qty: 1\u{2044}2 kg", "five", "x9",
];

const legalMetrologyCases = [
  ["compliant base pack", BASE],
  ["no texts at all", { ...BASE, texts: [] }],
  ...["net-quantity", "mrp", "manufacturer", "consumer-care", "country-of-origin"].map(role => [`missing ${role}`, without(role)]),
  ["only the first mrp text is format-checked", {
    ...BASE, texts: [...BASE.texts.filter(t => t.role !== "mrp"), text("m1", "mrp", "Rs 10"), text("m2", "mrp", "MRP 10")],
  }],
  ["a good first mrp hides a bad second one", {
    ...BASE, texts: [...BASE.texts.filter(t => t.role !== "mrp"), text("m1", "mrp", "MRP 10"), text("m2", "mrp", "Rs 10")],
  }],
  ["only the first net-quantity text is checked", {
    ...BASE, texts: [...BASE.texts, text("n2", "net-quantity", "lots")],
  }],
  ["tiny font everywhere", { ...BASE, texts: BASE.texts.map(t => ({ ...t, fontSizeMm: 0.8 })) }],
  ["font exactly at the floor", { ...BASE, texts: BASE.texts.map(t => ({ ...t, fontSizeMm: 1.5 })) }],
  ["font just under the floor", { ...BASE, texts: BASE.texts.map(t => ({ ...t, fontSizeMm: 1.4999999999999998 })) }],
  ["integer fonts on a big panel", { ...BASE, texts: BASE.texts.map(t => ({ ...t, fontSizeMm: 1, panelAreaMm2: 100000 })) }],
  ["odd font sizes print the JavaScript way", {
    ...BASE,
    texts: [
      text("a", "brand", "x", 1e-7), text("b", "brand", "x", 0.1 + 0.2), text("c", "brand", "x", 3.0000000000000004, 1e9),
      text("d", "brand", "x", 2.5, 50000), text("e", "brand", "x", 1e-300, 0), text("f", "brand", "x", 0.5, -1),
      text("g", "brand", "x", 123456789.125, 1e15), text("h", "brand", "x", 1, 10000),
    ],
  }],
  ["panel areas at every threshold", {
    ...BASE,
    texts: areas.filter(Number.isFinite).map((area, i) => text("p" + i, "other", "x", 2.4, area)),
  }],
  ...mrpTexts.map(value => [`mrp text ${JSON.stringify(value)}`, withRole("mrp", value)]),
  ...netQtyTexts.map(value => [`net quantity text ${JSON.stringify(value)}`, withRole("net-quantity", value)]),
];

write("rules_legal_metrology.json", {
  jsTrimRemoves: trimmed.map(unit => unit.toString(16).padStart(4, "0")),
  minLetterHeight: areas.map(area => ({ area: Object.is(area, -0) ? "-0" : String(area), height: String(rules.lmMinLetterHeightMm(area)) })),
  evaluate: cases(rules.evaluateLegalMetrology, legalMetrologyCases),
});

// ------------------------------------------------------------- india food ---

const fssaiCases = [
  ["compliant base pack", BASE],
  // Food categories get every finding; any other category (case and spaces count) gets none.
  ...["food", "beverage", "supplement", "cosmetic", "electronics", "Food", "food ", ""].map(category => [
    `category ${JSON.stringify(category)}`,
    { ...without("fssai-license", "veg-mark", "ingredients"), category, channel: "ecomm_courier", hasNutritionPanel: false },
  ]),
  ["license missing", without("fssai-license")],
  ...[
    "FSSAI Lic. No. 10012345678901", "1001234567890", "10012345678901", "100123456789012345", "1001 2345 6789 01",
    "Lic10012345678901x", "1001234567\n8901",
    devanagari("10012345678901"), fullwidth("10012345678901"), arabicIndic("10012345678901"), "",
  ].map(value => [`license text ${JSON.stringify(value)}`, withRole("fssai-license", value)]),
  ["only the first license text is checked", { ...BASE, texts: [text("l0", "fssai-license", "pending"), ...BASE.texts] }],
  ["non-veg mark counts", { ...BASE, texts: BASE.texts.map(t => (t.role === "veg-mark" ? { ...t, role: "nonveg-mark" } : t)) }],
  ["veg mark missing", without("veg-mark")],
  ["ingredients missing", without("ingredients")],
  ["allergens present", { ...BASE, texts: [...BASE.texts, text("a1", "allergens", "Contains: milk")] }],
  ["nutrition panel false", { ...BASE, hasNutritionPanel: false }],
  ["nutrition panel not given", omit(BASE, "hasNutritionPanel")],
  ...["ecomm_courier", "quick_commerce", "retail_shelf", "export", "ECOMM_COURIER", ""].map(channel => [`channel ${JSON.stringify(channel)}`, { ...BASE, channel }]),
  ["everything missing", { ...BASE, texts: [], channel: "quick_commerce", hasNutritionPanel: false }],
];

const eprSubstrates = [
  "SBS", "KRAFT", "RECYCLED_BOARD", "CORRUGATED", "MONO_PE", "MET_PET", "Paper", "kraft paper", "PET bottle", "HDPE jar",
  "Rigid tub", "Glass bottle", "Metallised film", "metallized PET", "METALLISZED", "Met-Alu", "MET_", "MET", "met-",
  "UNMET_X", "x met_y", "x\nmet-y", "1met-", "\u{e9}met_", "Emet_", "_met_", "\u{1f600}met_", "laminate", "LAMINATED board",
  "multilayer", "multi-layer", "pouch", "Polypropylene", "PP woven", "film", "plastic", "Jar", "BOTTLE", "rigid", "",
  "constructor", "hasOwnProperty", "isPrototypeOf", "__proto__", "toString",
  "\u{39c}\u{395}\u{3a4}_PET", "P\u{130}PE", "PLAST\u{130}C", "\u{212a}raft", "M\u{c9}T_x", "\u{130}met_", "\u{3a3}PE", "pe\u{307}",
];

const barcodeCases = [
  ["no barcode", omit(MINI, "barcode")],
  ...[
    { symbology: "EAN13", value: "8901234567890", heightMm: 12, magnification: 1 },
    { symbology: "EAN13", value: "8901234567891", heightMm: 8, magnification: 0.5 },
    { symbology: "EAN13", value: "8901234567890", heightMm: 9.99, magnification: 2.01 },
    { symbology: "EAN13", value: "8901234567890", heightMm: 10, magnification: 0.8 },
    { symbology: "EAN13", value: "8901234567890", heightMm: 10, magnification: 2 },
    { symbology: "EAN13", value: "8901234567890", heightMm: 10, magnification: 0.79 },
    { symbology: "EAN13", value: "8901234567890\n", heightMm: 12, magnification: 1 },
    { symbology: "EAN13", value: "", heightMm: 12, magnification: 1 },
    { symbology: "UPCA", value: "036000291452", heightMm: 12, magnification: 1 },
    { symbology: "UPCA", value: "036000291453", heightMm: 12, magnification: 1 },
    { symbology: "UPCA", value: "12345", heightMm: 12, magnification: 1 },
    { symbology: "UPCA", value: "03600029145\n", heightMm: 12, magnification: 1 },
    { symbology: "UPCA", value: "abc", heightMm: 5, magnification: 3 },
    { symbology: "QR", value: "https://example.com", heightMm: 9, magnification: 1 },
    { symbology: "QR", value: "x", heightMm: 10, magnification: 0.1 },
    { symbology: "GS128", value: "anything", heightMm: 1, magnification: 9 },
    { symbology: "ean13", value: "bad", heightMm: 1, magnification: 9 },
  ].map(barcode => [`barcode ${JSON.stringify(barcode)}`, { ...MINI, barcode }]),
];

// Characters (other than A-Z, a-z, "_" and "-") whose toLowerCase() contains
// a-z, "_" or "-": the only lowercasing the EPR patterns can tell apart.
const lowercaseToAscii = {};
for (let cp = 0; cp <= 0x10ffff; cp++) {
  if (cp >= 0xd800 && cp <= 0xdfff) continue;
  const ch = String.fromCodePoint(cp);
  if (/[A-Za-z_-]/.test(ch)) continue;
  const lower = ch.toLowerCase();
  if (/[a-z_-]/.test(lower)) lowercaseToAscii[cp.toString(16)] = lower;
}

write("rules_india_food.json", {
  fssai: cases(rules.evaluateFssai, fssaiCases),
  epr: cases(rules.evaluateEpr, eprSubstrates.map(substrate => [`substrate ${JSON.stringify(substrate)}`, { ...MINI, substrate }])),
  barcode: cases(rules.evaluateBarcodeRules, barcodeCases),
  lowercaseToAscii,
});

// ---------------------------------------------------- evaluate and approve ---

const evaluateCases = [
  ["compliant base pack", BASE],
  ["mrp missing", without("mrp")],
  ["tiny fonts", { ...BASE, texts: BASE.texts.map(t => ({ ...t, fontSizeMm: 0.8 })) }],
  ["bad barcode", { ...BASE, barcode: { symbology: "EAN13", value: "8901234567891", heightMm: 8, magnification: 0.5 } }],
  ["metallized substrate", { ...BASE, substrate: "MET_PET" }],
  ["cosmetic, no barcode, ecommerce", { ...omit(BASE, "barcode"), category: "cosmetic", channel: "ecomm_courier" }],
  ["empty texts, quick commerce", { ...BASE, texts: [], channel: "quick_commerce", hasNutritionPanel: false, substrate: "Paper" }],
  ["jurisdiction is only copied", { ...BASE, jurisdiction: "US", netQuantityG: 100, fillVolumeMl: 250 }],
  ["UPC-A value that is not 12 digits throws", { ...BASE, barcode: { symbology: "UPCA", value: "12345", heightMm: 12, magnification: 1 } }],
];

const fresh = rules.evaluateCompliance(BASE);
const blocked = rules.evaluateCompliance({ ...without("mrp", "manufacturer"), texts: without("mrp", "manufacturer").texts.map(t => ({ ...t, fontSizeMm: 0.8 })) });
// The same report with keys in the order Postgres's jsonb returns them
// (shorter keys first), which is what the approval route reads back.
const jsonbOrder = value => {
  if (Array.isArray(value)) return value.map(jsonbOrder);
  if (value === null || typeof value !== "object") return value;
  const keys = Object.keys(value).sort((a, b) => a.length - b.length || (a < b ? -1 : a > b ? 1 : 0));
  return Object.fromEntries(keys.map(k => [k, jsonbOrder(value[k])]));
};
const approveReports = [
  ["fresh report without blockers", fresh],
  ["fresh report in jsonb key order", jsonbOrder(fresh)],
  ["report with blockers", blocked],
  ["report with one blocker", rules.evaluateCompliance(without("mrp"))],
  ["already approved", { ...fresh, approvedByUserId: "u0", approvedAt: "2026-12-01T00:00:00.000Z" }],
  ["already approved wins over blockers", { ...blocked, approvedAt: "2026-12-01T00:00:00.000Z" }],
  ["approvedAt empty string is not approved", { ...fresh, approvedAt: "", extra: 1 }],
  ["approvedAt null is not approved", { approvedAt: null, ...fresh }],
  ["approvedAt 0 is not approved", { ...fresh, approvedAt: 0 }],
  ["approvedAt false is not approved", { ...fresh, approvedAt: false }],
  ["approvedAt \"0\" is approved", { ...fresh, approvedAt: "0" }],
  ["approvedAt {} is approved", { ...fresh, approvedAt: {} }],
  ["approvedAt [] is approved", { ...fresh, approvedAt: [] }],
  ["approvedByUserId without approvedAt keeps its place", { approvedByUserId: "old", ...fresh }],
  ["lowercase blocker severity does not count", { ...fresh, findings: [{ rule: "X", severity: "blocker", message: "m" }, { rule: "Y", message: "no severity" }] }],
  ["integer-like key moves first", { ...fresh, 7: "seven" }],
];

write("rules_evaluate.json", {
  rulesetVersion: rules.RULESET_VERSION,
  evaluate: cases(rules.evaluateCompliance, evaluateCases),
  approve: approveReports.map(([name, report]) => {
    const reportText = JSON.stringify(report);
    // Like the API, approve a copy parsed from JSON (the stored report).
    return { name, report: reportText, userId: "user-1", atIso: "2026-12-03T00:00:00.000Z", ...outcome(() => rules.approveCompliance(JSON.parse(reportText), "user-1", "2026-12-03T00:00:00.000Z")) };
  }),
});
