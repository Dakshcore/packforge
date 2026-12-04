// Dumps test fixtures from the TypeScript code in packages/collab, so the
// Python port (backend/app/domain/collab) is checked against the real thing.
//
//   node backend/tools/dump_collab_fixtures.mjs [output folder]
//
// Needs Node 22.18 or newer (it runs the .ts files directly). No npm install:
// packages/collab imports @packforge/shared, which packforge_modules.mjs
// resolves to packages/shared/src/index.ts. Writes
// backend/tests/fixtures/collab_*.json by default.
//
// Re-run it whenever packages/collab (or packages/shared) changes.
// tests/test_collab_fixtures.py re-runs it into a temporary folder and fails
// if the committed files differ.
//
// Inputs are stored as JSON *text*, which each side parses itself, so key order
// and number spelling (90 vs 90.0) reach both sides exactly as written. Results
// are stored as JSON.stringify text, so the Python side must also match key
// order and number printing, not just values.

import "./packforge_modules.mjs";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const collab = await import("@packforge/collab");
const shared = await import("@packforge/shared");

const outDir = process.argv[2] ?? join(dirname(fileURLToPath(import.meta.url)), "..", "tests", "fixtures");
mkdirSync(outDir, { recursive: true });

function write(name, data) {
  writeFileSync(join(outDir, name), JSON.stringify(data, null, 2) + "\n");
}

// Runs fn and records either its result as JSON text or the message it threw.
function outcome(fn) {
  try {
    return { result: JSON.stringify(fn()) };
  } catch (e) {
    return { throws: e instanceof Error ? e.message : String(e) };
  }
}

// xorshift32: a fixed seed makes every file reproducible.
function prng(seed) {
  return () => {
    seed ^= seed << 13; seed >>>= 0; seed ^= seed >>> 17; seed ^= seed << 5; seed >>>= 0;
    return seed;
  };
}

const prototypeNames = Object.getOwnPropertyNames(Object.prototype);

// ------------------------------------------------- JavaScript behaviour ---

// Every UTF-16 code unit that String.prototype.trim removes.
const trimmed = [];
for (let unit = 0; unit < 0x10000; unit++) if (String.fromCharCode(unit).trim() === "") trimmed.push(unit);

const trimInputs = [
  "  a b  ", " x　", "﻿x﻿", "\u001cx\u001f", "\u0085x\u0085", "​x​", "᠎x",
  "a\n", "😀 ", " \ud800 ", "\t\v\f\r\n  x", "", "   ",
];

// String(value), for values parsed from JSON text.
const stringInputs = [
  "null", "true", "false", "0", "-0", "1.5", "1e21", "1e20", "45.0", "0.1", `"s"`, `""`, "[]", "[1,[2,3]]",
  "[null]", `[1,null,"a",[null,true]]`, "{}", `{"a":1}`, "[{}]", "[[]]",
];

// a === b, for values each parsed from its own JSON text (so objects are distinct).
const strictPairs = [
  ["1", "1.0"], ["true", "1"], ["false", "0"], [`"1"`, "1"], ["null", "null"], ["null", "false"], ["null", "0"],
  ["{}", "{}"], ["[]", "[]"], ["-0", "0"], [`"a"`, `"a"`], [`"a"`, `"A"`], ["0", "false"], [`""`, "false"],
  ["350", "350.0"], ["1e21", "1000000000000000000000"], ["0.30000000000000004", "0.3"],
];

// Math.max / Math.min, numbers given as Number() spellings.
const spellings = ["0", "-0", "NaN", "1", "-1", "Infinity", "-Infinity", "0.35", "-0.35", "255", "255.5"];
const exact = x => (Object.is(x, -0) ? "-0" : String(x));

// What JSON.stringify writes for a number (js_number makes FastAPI write the same).
const responseNumbers = [
  "80", "80.5", "-0", "0", "6.3", "1e21", "1e20", "123456789012345680000", "9007199254740993",
  "1152921504606846976", "0.1", "3625", "1.5e300", "5e-324", "1e-7", "0.00001", "0.0001", "-2.5", "100.0",
];

write("collab_js.json", {
  prototypeNames: prototypeNames.map(name => {
    const v = ({})[name];
    return { name, type: typeof v, functionName: typeof v === "function" ? v.name : null };
  }),
  trimmedCodeUnits: trimmed,
  trim: trimInputs.map(input => ({ input, result: input.trim() })),
  string: stringInputs.map(json => ({ json, result: String(JSON.parse(json)) })),
  strictEquals: strictPairs.map(([a, b]) => ({ a, b, result: JSON.parse(a) === JSON.parse(b) })),
  minMax: spellings.flatMap(a => spellings.map(b => ({
    a, b, max: exact(Math.max(Number(a), Number(b))), min: exact(Math.min(Number(a), Number(b))),
  }))),
  responseNumbers: responseNumbers.map(spelling => ({ spelling, json: JSON.stringify(Number(spelling)) })),
});

// ---------------------------------------------------------------- billing ---

const ledgerOps = [
  { op: "spend", orgId: "org1", reason: "export", refId: "j0", nextId: "e0" },
  { op: "grant", orgId: "org1", reason: "subscription_grant", amount: "500", nextId: "e1" },
  { op: "spend", orgId: "org1", reason: "generation", refId: "job1", nextId: "e2" },
  { op: "spend", orgId: "org1", reason: "render", refId: "job2", nextId: "e3" },
  { op: "spend", orgId: "org2", reason: "export", refId: "j", nextId: "e4" },
  { op: "grant", orgId: "org2", reason: "purchase", amount: "5", nextId: "e5", refId: "pi_9" },
  { op: "spend", orgId: "org2", reason: "export", refId: "", nextId: "e6" },
  { op: "spend", orgId: "org2", reason: "render", refId: "x", nextId: "e7" },
  { op: "grant", orgId: "org2", reason: "purchase", amount: "0", nextId: "e8" },
  { op: "grant", orgId: "org2", reason: "purchase", amount: "-5", nextId: "e9" },
  { op: "grant", orgId: "org2", reason: "purchase", amount: "0.5", nextId: "e10", refId: "" },
  { op: "spend", orgId: "org2", reason: "render", refId: "y", nextId: "e11" },
  { op: "grant", orgId: "org2", reason: "purchase", amount: "9.5", nextId: "e12", refId: "pi_10" },
  { op: "spend", orgId: "org2", reason: "generation", refId: "z", nextId: "e13" },
  { op: "spend", orgId: "org2", reason: "generation", refId: "z2", nextId: "e14" },
  { op: "grant", orgId: "org1", reason: "purchase", amount: "1000000", nextId: "e15", refId: "pi_11" },
  { op: "grant", orgId: "org3", reason: "subscription_grant", amount: "30", nextId: "e16" },
  { op: "spend", orgId: "org3", reason: "generation", refId: "a", nextId: "e17" },
  { op: "spend", orgId: "org3", reason: "generation", refId: "b", nextId: "e18" },
  { op: "spend", orgId: "org3", reason: "generation", refId: "c", nextId: "e19" },
  { op: "spend", orgId: "org3", reason: "generation", refId: "d", nextId: "e20" },
];
let entries = [];
const ledgerChain = ledgerOps.map(step => {
  const run = () => step.op === "spend"
    ? collab.spendCredits(entries, step.orgId, step.reason, step.refId, step.nextId)
    : collab.grantCredits(entries, step.orgId, step.reason, JSON.parse(step.amount), step.nextId, step.refId);
  const res = outcome(run);
  if (res.result) entries = JSON.parse(res.result);
  const balances = Object.fromEntries(["org1", "org2", "org3", "org4"].map(o => [o, String(collab.balanceOf(entries, o))]));
  return { ...step, ...res, balances };
});

// The API's real call: the org's latest row only, as Prisma returns it (`toEntry`).
const fromRow = [
  { entries: `[{"id":"cx","orgId":"o","reason":"purchase","debit":0,"credit":4,"balanceAfter":4}]`, reason: "export" },
  { entries: `[{"id":"cx","orgId":"o","reason":"purchase","debit":0,"credit":5,"balanceAfter":5,"refId":"pi"}]`, reason: "export" },
  { entries: `[{"id":"cx","orgId":"o","reason":"render","debit":2,"credit":0,"balanceAfter":4.5,"refId":"r"}]`, reason: "export" },
  { entries: `[{"id":"cx","orgId":"o","reason":"render","debit":2,"credit":0,"balanceAfter":9.999999999999998}]`, reason: "generation" },
  { entries: `[{"id":"cx","orgId":"o","reason":"render","debit":2,"credit":0,"balanceAfter":2147483647}]`, reason: "render" },
  { entries: `[]`, reason: "generation" },
].map(c => ({ ...c, ...outcome(() => collab.spendCredits(JSON.parse(c.entries), "o", c.reason, "job", "new")) }));

const commissionArgs = [
  [14.5, 5000], [10, 100, 25], [10, 100, 20], [10, 100, 0], [10, 100, -0.0001], [10, 100, 20.000001],
  [0.5, 1, 1], [0.1, 3], [1.005, 1000], [-0.5, 1, 1], [99.99, 12345], [0.01, 1], [1e6, 1e6], [14.5, 5000, 5],
  [33.33, 3, 7.5], [0.3, 3, 5], [2.675, 1, 20], [0.07, 1, 1], [1.15, 1, 10], [0, 5000], [1e300, 1e10, 20],
];
const nextC = prng(0x1234abcd);
const pcts = [0, 1, 2.5, 5, 7.5, 10, 12.5, 15, 20];
for (let i = 0; i < 300; i++) {
  const price = (nextC() % 100000) / 100;
  const qty = 1 + (nextC() % 100000);
  const pct = nextC() % 10;
  commissionArgs.push(pct === 9 ? [price, qty] : [price, qty, pcts[pct]]);
}

const checkoutCases = [
  {}, { packCode: "CREDITS_100", planCode: "PRO" }, { packCode: "CREDITS_100" }, { packCode: "CREDITS_500" },
  { packCode: "NOPE" }, { packCode: "" }, { packCode: "", planCode: "PRO" }, { packCode: "credits_100" },
  { planCode: "PRO" }, { planCode: "BUSINESS" }, { planCode: "FREE" }, { planCode: "NOPE" }, { planCode: "" },
  { packCode: "CREDITS_100", planCode: "" }, { planCode: "pro" }, { packCode: "", planCode: "" },
  ...prototypeNames.flatMap(name => [{ packCode: name }, { planCode: name }]),
];
const packFields = ["code", "name", "credits", "inr"];
const planFields = ["code", "name", "monthlyInr", "monthlyCredits", "maxProjects", "watermarkExports"];
const checkoutItem = checkoutCases.map(args => {
  try {
    const item = collab.checkoutItem(args.packCode, args.planCode);
    const value = item.kind === "pack" ? item.pack : item.plan;
    const fields = item.kind === "pack" ? packFields : planFields;
    return {
      args, kind: item.kind, json: JSON.stringify(item), type: typeof value,
      reads: Object.fromEntries(fields.map(f => [f, String(value[f])])),
    };
  } catch (e) {
    return { args, throws: e.message };
  }
});

const free = `{"planCode":"FREE","subscriptionRef":null}`;
const onPro = `{"planCode":"PRO","subscriptionRef":"sub_2"}`;
const onBusinessNoRef = `{"planCode":"BUSINESS","subscriptionRef":""}`;
const pack = (packCode, amountPaise, currency) => JSON.stringify({ kind: "credit_pack", orgId: "o", packCode, amountPaise, currency, paymentRef: "pi_1" });
const planPaid = planCode => JSON.stringify({ kind: "plan_paid", orgId: "o", planCode, subscriptionRef: "sub_1", paymentRef: "in_1" });
const planEnded = subscriptionRef => JSON.stringify({ kind: "plan_ended", orgId: "o", subscriptionRef });
// [org, event, amountPaise is NaN?]. NaN is what payments.ts's num() gives when the gateway sends no amount.
const paymentCases = [
  [free, pack("CREDITS_100", 49900, "inr")], [free, pack("CREDITS_100", 49900, "INR")],
  [free, pack("CREDITS_100", 49900, "Inr")], [free, pack("CREDITS_100", 49900, "ınr")],
  [free, pack("CREDITS_100", 49900, "İNR")], [free, pack("CREDITS_100", 49900, "INR ")],
  [free, pack("CREDITS_100", 49900, "USD")], [free, pack("CREDITS_100", 49900, "")],
  [free, pack("CREDITS_100", 49900, "ｉｎｒ")],
  [free, pack("CREDITS_100", 100, "INR")], [free, pack("CREDITS_100", 49900.5, "INR")],
  [free, pack("CREDITS_100", 1e21, "INR")], [free, pack("CREDITS_100", -49900, "INR")],
  [free, pack("CREDITS_100", 0, "INR"), true],
  [free, `{"kind":"credit_pack","orgId":"o","packCode":"CREDITS_100","amountPaise":49900.0,"currency":"INR","paymentRef":"pi_f"}`],
  [free, pack("CREDITS_500", 199900, "inr")], [onPro, pack("CREDITS_500", 199900, "INR")],
  [free, pack("CREDITS_500", 49900, "INR")], [free, pack("", 49900, "INR")], [free, pack("NOPE", 1, "INR")],
  [free, pack("constructor", 49900, "INR")], [free, pack("toString", 49900, "USD")],
  [free, pack("__proto__", 0, "INR"), true], [free, pack("valueOf", 0, "inr")],
  [free, planPaid("PRO")], [free, planPaid("BUSINESS")], [onPro, planPaid("BUSINESS")], [free, planPaid("FREE")],
  [free, planPaid("")], [free, planPaid("NOPE")], [free, planPaid("pro")], [free, planPaid("toString")],
  [onPro, planPaid("__proto__")], [onPro, planPaid("constructor")],
  [onPro, planEnded("sub_1")], [onPro, planEnded("sub_2")], [onPro, planEnded("")], [free, planEnded("")],
  [free, planEnded("sub_1")], [onBusinessNoRef, planEnded("")],
  [onPro, `{"kind":"refund","orgId":"o","subscriptionRef":"sub_2"}`],
  [onPro, `{"kind":"refund","orgId":"o","subscriptionRef":"sub_9"}`],
];
const applyPayment = paymentCases.map(([org, event, nanAmount]) => {
  const ev = JSON.parse(event);
  if (nanAmount) ev.amountPaise = NaN;
  return { org, event, ...(nanAmount ? { nanAmount: true } : {}), ...outcome(() => collab.applyPayment(JSON.parse(org), ev)) };
});

write("collab_billing.json", {
  constants: JSON.stringify({ PLANS: collab.PLANS, COST_PER_ACTION: collab.COST_PER_ACTION, CREDIT_PACKS: collab.CREDIT_PACKS }),
  creditPackList: JSON.stringify(Object.values(collab.CREDIT_PACKS)),
  ledgerChain,
  fromRow,
  commissionInr: commissionArgs.map(args => {
    try {
      return { args: JSON.stringify(args), result: String(collab.commissionInr(...args)) };
    } catch (e) {
      return { args: JSON.stringify(args), throws: e.message };
    }
  }),
  checkoutItem,
  applyPayment,
});

// --------------------------------------------------- comments, approvals ---

const mentionBodies = [
  "hey @priya and @design-lead, cc @priya", "@a@b", "mail x@y.com", "@", "@@x", "@_-", "@josé", "@abc😀def", "(@x)",
  "@X @x", "a\n@b\t@c", "", "@1 @01 @1", "@" + "x".repeat(300), "@ü @ok", "@İx", "@ab_cd-ef.gh", "@a.b",
  "@ＡＢ", "email@@twice", "@-", "@_",
];

const comment = (changes, anchor) => JSON.stringify({
  id: "c1", designVersionHash: "h", authorId: "u1", body: "Foil looks thin @priya",
  anchor: anchor ?? { kind: "panel2d", panelId: "front", x: 10, y: 20 }, createdAtIso: "2026-12-05T09:30:12.345Z", ...changes,
});
const postCases = [
  comment({}),
  ...["", "   ", " 　", "﻿", "\u001c", "\u001f", "\u0085", "​", "᠎", " x ", "\n\t@a\n", " ", "😀"]
    .map(body => comment({ body })),
  comment({}, { kind: "panel2d", panelId: "", x: 1, y: 2 }),
  comment({}, { kind: "panel2d", x: 1, y: 2 }),
  comment({}, { kind: "panel2d", panelId: "front", y: 2 }),
  comment({}, { kind: "panel2d", panelId: "front", x: null, y: 2 }),
  comment({}, { kind: "panel2d", panelId: "front", x: 0, y: 0 }),
  comment({}, { kind: "panel2d", panelId: "front", x: 5 }),
  comment({}, { kind: "panel2d", panelId: null, x: 5 }),
  comment({}, { kind: "panel2d" }),
  comment({}, { y: 2, x: 1, kind: "panel2d", panelId: "p" }),
  comment({}, { kind: "point3d", point3d: [1, 2, 3] }),
  comment({}, { kind: "point3d" }),
  comment({}, { kind: "point3d", point3d: null }),
  comment({}, { kind: "point3d", point3d: [] }),
  comment({}, { kind: "point3d", panelId: "front", x: 1 }),
  comment({}, { kind: "other" }),
  comment({ mentions: ["old"], status: "resolved", body: "x @new" }),
  comment({ status: "resolved", id: "c2", body: "x" }, { kind: "panel2d" }),
];

const commentRow = changes => JSON.stringify({
  id: "cm1", designId: "d1", orgId: "o1", designVersionHash: "h", authorId: "u1", body: "b", mentions: ["priya"],
  anchor: { kind: "panel2d", panelId: "front", x: 1, y: 2 }, status: "open", createdAt: "2026-12-05T09:30:12.345Z",
  createdAtIso: "2026-12-05T09:30:12.345Z", ...changes,
});
const resolveCases = [commentRow({}), commentRow({ status: "resolved" }), commentRow({ status: "weird" }), commentRow({ status: "Resolved" })];
const withoutStatus = JSON.parse(commentRow({}));
delete withoutStatus.status;
resolveCases.push(JSON.stringify(withoutStatus));

const approval = (actorRole, extra = {}) => JSON.stringify({
  decision: "approved", designVersionHash: "h", actorId: "u", actorRole, atIso: "2026-12-05T09:30:12.345Z", ...extra,
});
const approvalTrail = `[${approval("Editor", { decision: "changes-requested", note: "fix kerning" })}]`;
const approvalRoles = ["Owner", "Editor", "Viewer", "", "Admin", "owner", ...prototypeNames];

const decisionTrail = JSON.stringify([
  { decision: "changes-requested", designVersionHash: "h1", actorId: "a", actorRole: "Editor", atIso: "t1" },
  { decision: "approved", designVersionHash: "h1", actorId: "b", actorRole: "Owner", atIso: "t2" },
  { decision: "approved", designVersionHash: "h2", actorId: "b", actorRole: "Owner", atIso: "t3" },
  { decision: "changes-requested", designVersionHash: "h2", actorId: "a", actorRole: "Editor", atIso: "t4", note: "n" },
  { decision: "approved", designVersionHash: "", actorId: "a", actorRole: "Editor", atIso: "t5" },
]);

write("collab_comments.json", {
  extractMentions: mentionBodies.map(body => ({ body, result: JSON.stringify(collab.extractMentions(body)) })),
  postComment: postCases.map(base => ({ base, ...outcome(() => collab.postComment(JSON.parse(base))) })),
  resolveComment: resolveCases.map(c => ({ comment: c, ...outcome(() => collab.resolveComment(JSON.parse(c), "u2")) })),
  recordApproval: approvalRoles.map(role => ({
    trail: approvalTrail, event: approval(role),
    ...outcome(() => collab.recordApproval(JSON.parse(approvalTrail), JSON.parse(approval(role)))),
  })),
  latestDecision: ["h1", "h2", "h3", ""].map(hash => ({
    trail: decisionTrail, hash, result: JSON.stringify(collab.latestDecision(JSON.parse(decisionTrail), hash)),
  })),
});

// ------------------------------------------------------- reorder and diff ---

// What Postgres keeps (copied from dump_shared_fixtures.mjs): jsonb orders keys
// shortest first, then by bytes; Prisma passes that order through.
function jsonbText(v) {
  if (Array.isArray(v)) return "[" + v.map(jsonbText).join(",") + "]";
  if (v !== null && typeof v === "object") {
    const keys = Object.keys(v).sort((a, b) =>
      Buffer.byteLength(a) - Buffer.byteLength(b) || Buffer.compare(Buffer.from(a), Buffer.from(b)));
    return "{" + keys.map(k => JSON.stringify(k) + ":" + jsonbText(v[k])).join(",") + "}";
  }
  return JSON.stringify(v);
}

const text = (id, txt, x, y) => ({ id, role: "brand", text: txt, x, y, fontSizeMm: 6, fontFamily: "Inter", anchor: "start", color: "#000" });
const panel = (panelId, texts) => ({ panelId, graphics: [], texts, finishes: [] });

const created = shared.createDesignDocument("d", "p", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350);
const withPanels = shared.bumpVersion(created, d => {
  d.panels = [panel("front", [text("t1", "Chai", 10, 20)]), panel("back", [])];
  d.params = { W: 41, L: 90.25, H: 150, "10": 1, "2": 3 };
});
const noHash = { ...created };
delete noHash.versionHash;

const reorderCases = [
  [JSON.stringify(created), created.versionHash],
  [JSON.stringify(created), "wrong"],
  [JSON.stringify(withPanels), withPanels.versionHash],
  [jsonbText(withPanels), withPanels.versionHash],
  [JSON.stringify(noHash), created.versionHash],
  [JSON.stringify({ ...created, versionHash: null }), created.versionHash],
  [JSON.stringify({ ...created, versionHash: 123 }), "123"],
];

// The packages/collab test's two documents.
const testA = shared.createDesignDocument("d", "p", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350);
const testB = shared.bumpVersion(testA, d => {
  d.materials.gsm = 400; d.params.L = 100;
  d.panels = [panel("front", [{ id: "t1", role: "brand", text: "NEW", x: 12, y: 12, fontSizeMm: 6, fontFamily: "Inter", anchor: "start", color: "#000" }])];
});
const doc = (params, panels, materials = { substrate: "SBS", gsm: 350 }) =>
  JSON.stringify({ id: "d", projectId: "p", templateCode: "STE", params, panels, materials, version: 1, versionHash: "h" });
const base = { L: 90, W: 40, H: 150 };

const diffCases = [
  ["packages/collab test", JSON.stringify(testA), JSON.stringify(testB)],
  ["packages/collab test, reversed", JSON.stringify(testB), JSON.stringify(testA)],
  ["identical", doc(base, [panel("front", [text("t1", "A", 1, 2)])]), doc(base, [panel("front", [text("t1", "A", 1, 2)])])],
  // Written by hand: JSON.stringify would already put "2" and "10" first, and then Python sees them first too.
  ["integer-like param keys come first", `{"params":{"W":1,"10":3,"L":2,"2":4,"H":5},"panels":[],"materials":{"substrate":"S","gsm":1}}`, `{"params":{"W":9,"L":9,"10":9,"2":9,"H":5},"panels":[],"materials":{"substrate":"S","gsm":1}}`],
  ["param missing from b", doc(base, []), doc({ L: 90, W: 40 }, [])],
  ["param only in b is not reported", doc({ L: 90 }, []), doc({ L: 90, W: 40 }, [])],
  ["param name inherited by every object", doc({ constructor: 1, toString: 2 }, []), doc({ toString: 2 }, [])],
  ["90 and 90.0 are the same number", `{"params":{"L":90},"panels":[],"materials":{"substrate":"SBS","gsm":350}}`, `{"params":{"L":90.0},"panels":[],"materials":{"substrate":"SBS","gsm":350.0}}`],
  ["substrate only", doc(base, []), doc(base, [], { substrate: "Kraft", gsm: 350 })],
  ["gsm only", doc(base, []), doc(base, [], { substrate: "SBS", gsm: 350.5 })],
  ["panel deleted", doc(base, [panel("front", [text("t1", "A", 1, 2), text("t2", "B", 1, 2)])]), doc(base, [])],
  ["panel added", doc(base, []), doc(base, [panel("front", [text("t1", "A", 1, 2), text("t2", "B", 1, 2)])])],
  ["text moved in x", doc(base, [panel("front", [text("t1", "A", 1, 2)])]), doc(base, [panel("front", [text("t1", "A", 1.5, 2)])])],
  ["text moved in y", doc(base, [panel("front", [text("t1", "A", 1, 2)])]), doc(base, [panel("front", [text("t1", "A", 1, -2)])])],
  ["text changed and moved", doc(base, [panel("front", [text("t1", "A", 1, 2)])]), doc(base, [panel("front", [text("t1", "B", 0, 0)])])],
  ["text deleted from a kept panel", doc(base, [panel("front", [text("t1", "A", 1, 2), text("t2", "B", 3, 4)])]), doc(base, [panel("front", [text("t2", "B", 3, 4)])])],
  ["text added to a kept panel", doc(base, [panel("front", [text("t2", "B", 3, 4)])]), doc(base, [panel("front", [text("t1", "A", 1, 2), text("t2", "B", 3, 4)])])],
  ["text moved to another panel", doc(base, [panel("front", [text("t1", "A", 1, 2)]), panel("back", [])]), doc(base, [panel("front", []), panel("back", [text("t1", "A", 1, 2)])])],
  ["duplicate panel ids: first match wins", doc(base, [panel("front", [text("t1", "A", 1, 2)]), panel("front", [text("t2", "B", 1, 2)])]), doc(base, [panel("front", [text("t1", "A", 1, 2)]), panel("front", [text("t2", "C", 1, 2)])])],
  ["duplicate text ids: first match wins", doc(base, [panel("front", [text("t1", "A", 1, 2), text("t1", "B", 1, 2)])]), doc(base, [panel("front", [text("t1", "A", 1, 2), text("t1", "C", 5, 2)])])],
  ["only graphics and styling change: nothing reported", doc(base, [panel("front", [text("t1", "A", 1, 2)])]), doc(base, [{ panelId: "front", graphics: [{ id: "g", kind: "svg", svg: "<svg/>", source: "ai" }], texts: [{ ...text("t1", "A", 1, 2), color: "#fff", role: "mrp" }], finishes: [] }])],
  ["empty text and unicode", doc(base, [panel("front", [text("t1", "", 1, 2)])]), doc(base, [panel("front", [text("t1", "Chai 😀 — ₹45", 1, 2)])])],
  ["0 and -0", `{"params":{"L":0},"panels":[{"panelId":"f","texts":[{"id":"t","text":"a","x":0,"y":-0}]}],"materials":{"substrate":"S","gsm":0}}`, `{"params":{"L":-0},"panels":[{"panelId":"f","texts":[{"id":"t","text":"a","x":-0,"y":0}]}],"materials":{"substrate":"S","gsm":-0.0}}`],
  ["jsonb key order (read back from the database)", jsonbText(JSON.parse(doc({ W: 1, L: 2, "10": 3, H: 4 }, [panel("front", [text("t1", "A", 1, 2)])]))), doc({ L: 9, W: 1, H: 9 }, [panel("front", [text("t1", "B", 1, 2)])])],
];

// Random documents built from a few ids, so panels and texts collide often.
const nextD = prng(0x5eed1e55);
const pick = list => list[nextD() % list.length];
function randomDoc() {
  const params = {};
  for (const k of ["L", "W", "H", "10", "2", "flap"]) if (nextD() % 3 !== 0) params[k] = pick([90, 90.5, 40, 150, 0, 12.25]);
  const panels = [];
  const panelCount = nextD() % 5;
  for (let i = 0; i < panelCount; i++) {
    const texts = [];
    const textCount = nextD() % 4;
    for (let j = 0; j < textCount; j++) texts.push({ id: pick(["t1", "t2", "t3", "t1"]), text: pick(["A", "B", "Chai 😀", ""]), x: pick([0, 1, 1.5, 10]), y: pick([0, 2, 2.5]) });
    panels.push({ panelId: pick(["front", "back", "left", "front"]), texts });
  }
  return JSON.stringify({ params, panels, materials: { substrate: pick(["SBS", "Kraft"]), gsm: pick([300, 350, 350.5]) } });
}
for (let i = 0; i < 120; i++) diffCases.push(["random " + i, randomDoc(), randomDoc()]);

write("collab_reorder.json", {
  reorderFromSnapshot: reorderCases.map(([snapshot, pinned]) => ({
    snapshot, pinned, ...outcome(() => collab.reorderFromSnapshot(JSON.parse(snapshot), { pinnedVersionHash: pinned, qty: 5000 })),
  })),
  diffDocuments: diffCases.map(([name, a, b]) => ({ name, a, b, result: JSON.stringify(collab.diffDocuments(JSON.parse(a), JSON.parse(b))) })),
});

// -------------------------------------------------------------- analytics ---

const funnels = [
  { projects: 100, designs: 80, exports: 40, rfqs: 20, quotes: 12, orders: 6 },
  { projects: 0, designs: 0, exports: 0, rfqs: 0, quotes: 0, orders: 0 },
  { projects: 0, designs: 5, exports: 3, rfqs: 0, quotes: 2, orders: 1 },
  { projects: 1, designs: 3, exports: 7, rfqs: 1, quotes: 4, orders: 1 },
  { projects: 16, designs: 1, exports: 8, rfqs: 1, quotes: 3, orders: 2 },
  { projects: 200, designs: 1, exports: 2000, rfqs: 1, quotes: 40, orders: 1 },
  { projects: 3, designs: 2, exports: 3, rfqs: 1, quotes: 7, orders: 6 },
];
const nextA = prng(0xa11a1155);
for (let i = 0; i < 300; i++) {
  const n = () => (nextA() % 5 === 0 ? 0 : nextA() % 1000);
  funnels.push({ projects: n(), designs: n(), exports: n(), rfqs: n(), quotes: n(), orders: n() });
}

write("collab_analytics.json", {
  conversionRates: funnels.map(f => ({ counts: JSON.stringify(f), result: JSON.stringify(collab.conversionRates(f)) })),
});

// ------------------------------------------------------------------ color ---

const nextK = prng(0xc0101234);
const unit = () => ((nextK() % 2001) - 1000) / 1000; // -1 .. 1, three decimals
const feedbackCases = [
  [`{"brightness":0,"saturation":0}`, `{"orderId":"o1","designVersionHash":"h","observedBrightnessDelta":0.2,"observedSaturationDelta":0}`],
  [`{"brightness":0.35,"saturation":-0.35}`, `{"orderId":"o","designVersionHash":"h","observedBrightnessDelta":1,"observedSaturationDelta":-1}`],
  [`{"brightness":-0.0,"saturation":0}`, `{"orderId":"o","designVersionHash":"h","observedBrightnessDelta":-0.0,"observedSaturationDelta":0}`],
];
for (let i = 0; i < 150; i++) {
  feedbackCases.push([
    JSON.stringify({ brightness: unit() * 0.35, saturation: unit() * 0.35 }),
    JSON.stringify({ orderId: "o", designVersionHash: "h", observedBrightnessDelta: unit(), observedSaturationDelta: unit() }),
  ]);
}
// Twenty observations of +1 in a row, as in the packages/collab test: the offset saturates at MAX_OFFSET.
let cal = { brightness: 0, saturation: 0 };
const feedbackChain = [];
for (let i = 0; i < 20; i++) {
  cal = collab.applyFeedback(cal, { orderId: "o" + i, designVersionHash: "h", observedBrightnessDelta: 1, observedSaturationDelta: -0.5 });
  feedbackChain.push(JSON.stringify(cal));
}

const renderCases = [
  ["[128,128,128]", `{"brightness":0.1,"saturation":0}`],
  ["[0,0,0]", `{"brightness":0.35,"saturation":0.35}`],
  ["[255,255,255]", `{"brightness":0.35,"saturation":0.35}`],
  ["[255,0,0]", `{"brightness":-0.35,"saturation":0.35}`],
  ["[0,0,255]", `{"brightness":-0.35,"saturation":-0.35}`],
  ["[127.5,0.5,254.5]", `{"brightness":0,"saturation":0}`],
  ["[10,200,30]", `{"brightness":0,"saturation":0}`],
];
for (let i = 0; i < 300; i++) {
  renderCases.push([
    JSON.stringify([nextK() % 256, nextK() % 256, nextK() % 256]),
    JSON.stringify({ brightness: unit() * 0.35, saturation: unit() * 0.35 }),
  ]);
}

write("collab_color.json", {
  MAX_OFFSET: String(collab.MAX_OFFSET),
  applyFeedback: feedbackCases.map(([current, fb]) => ({ current, feedback: fb, result: JSON.stringify(collab.applyFeedback(JSON.parse(current), JSON.parse(fb))) })),
  feedbackChain,
  correctedRender: renderCases.map(([rgb, c]) => ({ rgb, cal: c, result: JSON.stringify(collab.correctedRender(JSON.parse(rgb), JSON.parse(c))) })),
});
