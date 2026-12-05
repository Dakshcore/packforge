// Records what apps/api/src/payments.ts does with webhook signatures, gateway
// events and checkouts, so the Python port (backend/app/services/payments.py)
// is checked against the real code, case by case.
//
//   node backend/tools/dump_payments_fixtures.mjs [output folder]
//
// Needs Node 22.18 or newer (it runs the .ts files directly). No npm install:
// payments.ts imports HttpException from @nestjs/common, which is replaced here
// by a small stand-in with the same constructor (message, status), and its
// @packforge/collab imports are types only. Writes
// backend/tests/fixtures/payments.json by default.
//
// Nothing goes over the network to Stripe or Razorpay: fetch is replaced for
// every checkout case. The "unreachable" cases send the request to 127.0.0.1
// instead (a closed port, or a local server that never answers), so their
// error messages are the ones Node's real fetch produces.
//
// Re-run it whenever payments.ts changes. tests/test_payments_fixtures.py
// re-runs it into a temporary folder and fails if the committed file differs.
//
// Bytes (request bodies) are stored as hex, so invalid UTF-8 reaches Python
// unchanged. Header values are stored as text, one character per byte, the
// way Node reads header bytes (Latin-1). Results are stored as JSON text
// written by `show()` below, which marks NaN and Infinity instead of letting
// JSON.stringify turn them into null.

import "./packforge_modules.mjs";
import { createHmac } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import http from "node:http";
import { registerHooks } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const NEST_STUB =
  "data:text/javascript," +
  encodeURIComponent(
    "export class HttpException extends Error { constructor(response, status) { super(response); this.status = status; } getStatus() { return this.status; } }",
  );
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === "@nestjs/common") return { url: NEST_STUB, shortCircuit: true };
    return nextResolve(specifier, context);
  },
});

const here = dirname(fileURLToPath(import.meta.url));
const payments = await import(new URL("../../apps/api/src/payments.ts", import.meta.url).href);
const collab = await import("@packforge/collab");

const outDir = process.argv[2] ?? join(here, "..", "tests", "fixtures");
mkdirSync(outDir, { recursive: true });

// JSON text of a result, with non-finite numbers kept visible.
const show = (value) =>
  JSON.stringify(value, (_key, v) => (typeof v === "number" && !Number.isFinite(v) ? { $number: String(v) } : v));
const hex = (buffer) => Buffer.from(buffer).toString("hex");
const hmac = (secret, data) => createHmac("sha256", secret).update(data).digest("hex");

// xorshift32: a fixed seed makes the file reproducible.
function prng(seed) {
  return () => {
    seed ^= seed << 13; seed >>>= 0; seed ^= seed >>> 17; seed ^= seed << 5; seed >>>= 0;
    return seed;
  };
}
const rand = prng(0x5eed9);
const pick = (list) => list[rand() % list.length];

// ------------------------------------------------------------ JS helpers ---

// Number(text): how verifyStripe reads `t`.
const numberInputs = [
  "", " ", "  \t\n", "12", " 12 ", "\u00a012\u00a0", "\ufeff12", "\u200b12", "12\u2028", "\u300012",
  "1e3", "1E3", "1e+3", "1e-3", ".5", "5.", ".", "+", "-", "+5", "-5", "+.5", "-.5e1", "1.e2", ".e1", "e1", "1e",
  "0x1f", "0X1F", "-0x1f", "+0x1f", "0x", "0xg", "0b101", "0B11", "0b2", "0o17", "0O17", "0o8", "017", "00012", "08", "0.0",
  "1_000", "1,000", "Infinity", "-Infinity", "+Infinity", "infinity", "INFINITY", "Inf", "NaN", "nan", "1e400", "-1e400",
  "-0", "+0", "0.0000001", "123abc", "abc", "١٢", "１２", "1700000000", "1700000000.0", "1.7e9", "0x6553f100",
  "9007199254740993", "1e21", "123456789012345678901234567890", "0x1fffffffffffff1", "4.9e-324", "1e-400", "t", "=",
];
const numbers = numberInputs.map((text) => {
  const n = Number(text);
  return { text, number: show(n), isInteger: Number.isInteger(n), string: String(n) };
});

// Buffer.toString("utf8"): how the Stripe check and JSON.parse read the body.
// Hand-picked invalid sequences, then random bytes.
const utf8Inputs = [
  [0x41], [0x80], [0xbf], [0xc0, 0x80], [0xc1, 0xbf], [0xc2], [0xc2, 0x41], [0xc2, 0xa9], [0xe0, 0x80, 0x80], [0xe0, 0xa0],
  [0xe0, 0xa0, 0x80], [0xed, 0x9f, 0xbf], [0xed, 0xa0, 0x80], [0xed, 0xbf, 0xbf], [0xee, 0x80], [0xef, 0xbb, 0xbf, 0x41],
  [0xf0, 0x80, 0x80, 0x80], [0xf0, 0x90, 0x80], [0xf0, 0x90, 0x80, 0x80], [0xf4, 0x8f, 0xbf, 0xbf], [0xf4, 0x90, 0x80, 0x80],
  [0xf5, 0x80, 0x80, 0x80], [0xf8, 0x88, 0x80, 0x80, 0x80], [0xfe], [0xff], [0xe2, 0x82], [0xe2, 0x82, 0x41], [0xe2, 0x41, 0x82],
  [0xf0, 0x9f, 0x98], [0xf0, 0x9f, 0x98, 0x80], [0xf0, 0x9f, 0x41, 0x80], [0x7b, 0xed, 0xa0, 0x80, 0xc0, 0x80, 0x7d],
];
for (let n = 0; n < 300; n++) {
  const length = 1 + (rand() % 8);
  const bytes = [];
  for (let i = 0; i < length; i++) bytes.push(rand() % 4 === 0 ? 0x41 + (rand() % 26) : 0x80 + (rand() % 128));
  utf8Inputs.push(bytes);
}
const utf8 = utf8Inputs.map((bytes) => ({ hex: hex(bytes), text: Buffer.from(bytes).toString("utf8") }));

// JSON.parse(raw.toString("utf8")): what the controller accepts as a webhook body.
const jsonInputs = [
  '{"id":"evt_1"}', ' \t\r\n{"a":[1,2.5,-0,1e400,"x"]} ', "\ufeff{}", "[]", "5", '"x"', "true", "null", "NaN", "Infinity",
  "{'a':1}", '{"a":1,}', "", " ", '{"a":"\u0001"}', '{"a":"\\ud800"}', '{"a":1}{"b":2}', "01", "-", "1.", '{"a":1e999}',
  '{"__proto__":{"id":"x"},"id":"y"}', '{"a":1,"a":2}', '{"a":"\\u00e9\u00e9"}', "{\u00a0}", '{"a":0x10}', "[1,]",
];
const jsonCases = jsonInputs.map((text) => {
  try {
    return { hex: hex(Buffer.from(text, "utf8")), ok: true, value: show(JSON.parse(Buffer.from(text, "utf8").toString("utf8"))) };
  } catch {
    return { hex: hex(Buffer.from(text, "utf8")), ok: false };
  }
});

// ------------------------------------------------------ webhook secrets ---

const secretInputs = [undefined, "", "   ", "whsec_x", "  whsec_x  ", "\u00a0whsec_x\u00a0", "\twhsec x\n", "\ufeffwhsec_x"];
const webhookSecrets = [];
for (const provider of ["stripe", "razorpay"]) {
  const name = provider === "stripe" ? "STRIPE_WEBHOOK_SECRET" : "RAZORPAY_WEBHOOK_SECRET";
  for (const value of secretInputs) {
    delete process.env[name];
    if (value !== undefined) process.env[name] = value;
    webhookSecrets.push({ provider, value: value ?? null, result: payments.webhookSecret(provider) });
    delete process.env[name];
  }
}

// ------------------------------------------------------- verifyStripe ---

const NOW = 1700000000;
const SECRET = "whsec_fixture";
const BODY = Buffer.from(JSON.stringify({ id: "evt_1", type: "checkout.session.completed", data: { object: { amount_total: 49900 } } }));
const sigFor = (t, raw = BODY, secret = SECRET) => hmac(secret, String(t) + "." + raw.toString("utf8"));
const good = sigFor(NOW);
const stripeCases = [];
function stripeCase(label, header, { raw = BODY, secret = SECRET, now = NOW } = {}) {
  stripeCases.push({ label, rawHex: hex(raw), header, secret, now, result: payments.verifyStripe(raw, header, secret, now) });
}
stripeCase("valid", `t=${NOW},v1=${good}`);
stripeCase("spaces around parts", ` t=${NOW} ,  v1=${good} `);
stripeCase("NBSP and tab around parts (JS trim removes them)", `\u00a0t=${NOW},\tv1=${good}\u00a0`);
stripeCase("second v1 matches", `t=${NOW},v1=${"0".repeat(64)},v1=${good}`);
stripeCase("v1 before t", `v1=${good},t=${NOW}`);
stripeCase("v0 and v1", `t=${NOW},v0=${good},v1=${good}`);
stripeCase("only v0", `t=${NOW},v0=${good}`);
stripeCase("missing t", `v1=${good}`);
stripeCase("t without =", `t,v1=${good}`);
stripeCase("empty t is Number('') = 0", `t=,v1=${good}`);
stripeCase("t of spaces only", `t=   ,v1=${good}`);
stripeCase("non-numeric t", `t=abc,v1=${good}`);
stripeCase("fractional t", `t=${NOW}.5,v1=${good}`);
stripeCase("t with .0", `t=${NOW}.0,v1=${good}`);
stripeCase("t with trailing dot", `t=${NOW}.,v1=${good}`);
stripeCase("hex t", `t=0x${NOW.toString(16)},v1=${good}`);
stripeCase("binary t", `t=0b${NOW.toString(2)},v1=${good}`);
stripeCase("octal t", `t=0o${NOW.toString(8)},v1=${good}`);
stripeCase("plus sign t", `t=+${NOW},v1=${good}`);
stripeCase("leading zero t", `t=0${NOW},v1=${good}`);
stripeCase("exponent t", `t=1.7e9,v1=${good}`);
stripeCase("signed over the header's own spelling of t", `t=1.7e9,v1=${hmac(SECRET, "1.7e9." + BODY.toString("utf8"))}`);
stripeCase("Infinity t", `t=Infinity,v1=${good}`);
stripeCase("-Infinity t", `t=-Infinity,v1=${good}`);
stripeCase("underscore t", `t=1_700_000_000,v1=${good}`);
stripeCase("space after =", `t= ${NOW},v1=${good}`);
stripeCase("space before =", `t =${NOW},v1=${good}`);
stripeCase("upper-case T", `T=${NOW},v1=${good}`);
stripeCase("first t wins (stale)", `t=${NOW - 1000},t=${NOW},v1=${good}`);
stripeCase("first t wins (fresh)", `t=${NOW},t=${NOW - 1000},v1=${good}`);
stripeCase("extra = after t", `t=${NOW}=junk,v1=${good}`);
stripeCase("extra = after v1", `t=${NOW},v1=${good}=junk`);
stripeCase("empty v1", `t=${NOW},v1=`);
stripeCase("v1 without =", `t=${NOW},v1`);
stripeCase("upper-case signature", `t=${NOW},v1=${good.toUpperCase()}`);
stripeCase("63-character signature", `t=${NOW},v1=${good.slice(0, 63)}`);
stripeCase("65-character signature", `t=${NOW},v1=${good}0`);
stripeCase("signature with a Latin-1 character", `t=${NOW},v1=${good.slice(0, 63)}\u00e9`);
stripeCase("signature with spaces inside", `t=${NOW},v1=${good.slice(0, 32)} ${good.slice(33)}`);
stripeCase("300 s old", `t=${NOW - 300},v1=${sigFor(NOW - 300)}`);
stripeCase("301 s old", `t=${NOW - 301},v1=${sigFor(NOW - 301)}`);
stripeCase("300 s ahead", `t=${NOW + 300},v1=${sigFor(NOW + 300)}`);
stripeCase("301 s ahead", `t=${NOW + 301},v1=${sigFor(NOW + 301)}`);
stripeCase("600 s old", `t=${NOW - 600},v1=${sigFor(NOW - 600)}`);
stripeCase("t = 0 near the epoch", `t=0,v1=${sigFor(0)}`, { now: 200 });
stripeCase("t = -0 prints as 0", `t=-0,v1=${sigFor(0)}`, { now: 200 });
stripeCase("negative t", `t=-100,v1=${sigFor(-100)}`, { now: 100 });
stripeCase("huge t", `t=1e21,v1=${good}`);
stripeCase("t beyond 2^53", `t=9007199254740993,v1=${good}`);
stripeCase("wrong secret", `t=${NOW},v1=${sigFor(NOW, BODY, "whsec_wrong")}`);
stripeCase("tampered body", `t=${NOW},v1=${good}`, { raw: Buffer.from(BODY.toString("utf8").replace("49900", "99900")) });
stripeCase("empty header", "");
stripeCase("only commas", ", ,");
stripeCase("two headers joined by Node", `t=${NOW},v1=${"f".repeat(64)}, t=${NOW},v1=${good}`);
stripeCase("non-ASCII secret (UTF-8 key)", `t=${NOW},v1=${sigFor(NOW, BODY, "whsec_\u00e9\u20ac")}`, { secret: "whsec_\u00e9\u20ac" });
const BOM_BODY = Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), BODY]);
stripeCase("body with a byte-order mark", `t=${NOW},v1=${sigFor(NOW, BOM_BODY)}`, { raw: BOM_BODY });
stripeCase("empty body", `t=${NOW},v1=${sigFor(NOW, Buffer.alloc(0))}`, { raw: Buffer.alloc(0) });
for (const bytes of utf8Inputs.slice(0, 32)) {
  const raw = Buffer.concat([Buffer.from('{"id":"'), Buffer.from(bytes), Buffer.from('"}')]);
  // TS signs over the body decoded as UTF-8 (invalid bytes become U+FFFD), so
  // only the first matches; the second is how Stripe itself signs (raw bytes).
  stripeCase("invalid UTF-8, signed over the decoded text " + hex(bytes), `t=${NOW},v1=${sigFor(NOW, raw)}`, { raw });
  const overBytes = createHmac("sha256", SECRET).update(Buffer.concat([Buffer.from(NOW + "."), raw])).digest("hex");
  stripeCase("invalid UTF-8, signed over the bytes " + hex(bytes), `t=${NOW},v1=${overBytes}`, { raw });
}
// Generated headers: a timestamp part (usually), one or two signature parts
// (usually), sometimes junk, in random order, spelling and spacing.
const part = (key, value) => key + (value === undefined ? "" : "=" + value);
const tKeys = ["t", "t", "t", "t", "t", "t", "t", " t", "t ", "T", "t\u00a0", "\u00a0t"];
const tValues = [
  String(NOW), String(NOW), String(NOW - 299), String(NOW + 299), String(NOW - 301), String(NOW + 1000), "", "abc",
  "0x" + NOW.toString(16), "1.5", " " + NOW, NOW + "=x", NOW + ".0", "+" + NOW, undefined,
];
const vKeys = ["v1", "v1", "v1", "v1", "v0", "v1 ", "\tv1", "V1"];
const vValues = () => [good, good, good, good.toUpperCase(), good.slice(1), good + " ", "", undefined, "0".repeat(64)];
const junk = ["", "x", "x=1", "=", "==", "v2=abc", "scheme=v1"];
for (let n = 0; n < 400; n++) {
  const parts = [];
  if (rand() % 5 !== 0) parts.push(part(pick(tKeys), pick(tValues)));
  const signatures = rand() % 5 === 0 ? 0 : 1 + (rand() % 2);
  for (let i = 0; i < signatures; i++) parts.push(part(pick(vKeys), pick(vValues())));
  if (rand() % 3 === 0) parts.push(pick(junk));
  for (let i = parts.length - 1; i > 0; i--) {
    const j = rand() % (i + 1);
    [parts[i], parts[j]] = [parts[j], parts[i]];
  }
  stripeCase("generated " + n, parts.join(pick([",", ", ", " ,", ",,", " , "])));
}

// ----------------------------------------------------- verifyRazorpay ---

const RZP_SECRET = "rzp_fixture_secret";
const RZP_BODY = Buffer.from(JSON.stringify({ event: "order.paid", payload: {} }));
const rzpGood = hmac(RZP_SECRET, RZP_BODY);
const razorpayCases = [];
function razorpayCase(label, header, { raw = RZP_BODY, secret = RZP_SECRET } = {}) {
  razorpayCases.push({ label, rawHex: hex(raw), header, secret, result: payments.verifyRazorpay(raw, header, secret) });
}
razorpayCase("valid", rzpGood);
razorpayCase("spaces around", `  ${rzpGood}  `);
razorpayCase("NBSP and tab around (JS trim removes them)", `\u00a0${rzpGood}\t`);
razorpayCase("empty header", "");
razorpayCase("spaces only", "   ");
razorpayCase("upper-case signature", rzpGood.toUpperCase());
razorpayCase("63 characters", rzpGood.slice(0, 63));
razorpayCase("65 characters", rzpGood + "a");
razorpayCase("a Latin-1 character", rzpGood.slice(0, 63) + "\u00e9");
razorpayCase("two headers joined by Node", `${rzpGood}, ${rzpGood}`);
razorpayCase("sha256= prefix", "sha256=" + rzpGood);
razorpayCase("wrong secret", hmac("wrong", RZP_BODY));
razorpayCase("tampered body", rzpGood, { raw: Buffer.from(RZP_BODY.toString("utf8").replace("order", "Order")) });
razorpayCase("non-ASCII secret (UTF-8 key)", hmac("s\u00e9cret\u20ac", RZP_BODY), { secret: "s\u00e9cret\u20ac" });
razorpayCase("empty body", hmac(RZP_SECRET, Buffer.alloc(0)), { raw: Buffer.alloc(0) });
for (const bytes of utf8Inputs.slice(0, 32)) {
  const raw = Buffer.concat([Buffer.from('{"x":"'), Buffer.from(bytes), Buffer.from('"}')]);
  razorpayCase("invalid UTF-8, signed over the bytes " + hex(bytes), hmac(RZP_SECRET, raw), { raw });
}

// ------------------------------------------------------ event parsing ---

const session = (extra = {}) => ({
  id: "cs_1", mode: "payment", payment_status: "paid", amount_total: 49900, currency: "inr", payment_intent: "pi_1",
  client_reference_id: "org-ref", metadata: { orgId: "org-pay", packCode: "CREDITS_100" }, ...extra,
});
const evt = (type, object, extra = {}) => JSON.stringify({ id: "evt_1", type, data: { object }, ...extra });
const stripeBodies = [
  evt("checkout.session.completed", session()),
  evt("checkout.session.completed", session({ mode: "subscription" })),
  evt("checkout.session.completed", session({ mode: undefined })),
  evt("checkout.session.completed", session({ payment_status: "unpaid" })),
  evt("checkout.session.completed", session({ payment_status: undefined })),
  evt("checkout.session.completed", session({ payment_status: 1 })),
  evt("checkout.session.completed", session({ payment_status: "no_payment_required" })),
  evt("checkout.session.completed", session({ metadata: undefined })),
  evt("checkout.session.completed", session({ metadata: { orgId: "", packCode: "CREDITS_500" } })),
  evt("checkout.session.completed", session({ metadata: { orgId: 123, packCode: 5 } })),
  evt("checkout.session.completed", session({ metadata: [], client_reference_id: null })),
  evt("checkout.session.completed", session({ payment_intent: undefined })),
  evt("checkout.session.completed", session({ payment_intent: null })),
  evt("checkout.session.completed", session({ payment_intent: { id: "pi_expanded" } })),
  evt("checkout.session.completed", session({ payment_intent: "", id: "" })),
  evt("checkout.session.completed", session({ currency: undefined })),
  evt("checkout.session.completed", session({ currency: "INR" })),
  evt("checkout.session.completed", session({ amount_total: "49900" })),
  evt("checkout.session.completed", session({ amount_total: null })),
  evt("checkout.session.completed", session({ amount_total: true })),
  evt("checkout.session.completed", session({ amount_total: undefined })),
  evt("checkout.session.completed", session({ amount_total: -0 })),
  '{"id":"evt_1","type":"checkout.session.completed","data":{"object":{"mode":"payment","payment_status":"paid","amount_total":49900.0}}}',
  '{"id":"evt_1","type":"checkout.session.completed","data":{"object":{"mode":"payment","payment_status":"paid","amount_total":1e400}}}',
  '{"id":"evt_1","type":"checkout.session.completed","data":{"object":{"mode":"payment","payment_status":"paid","amount_total":123456789012345678901234567890}}}',
  '{"id":"evt_1","type":"checkout.session.completed","data":{"object":{"mode":"payment","payment_status":"paid","amount_total":-0.0}}}',
  '{"id":"evt_1","type":"checkout.session.completed","data":{"object":{"mode":"payment","payment_status":"paid","amount_total":4.99e4}}}',
  evt("checkout.session.completed", null),
  evt("checkout.session.completed", []),
  JSON.stringify({ id: "evt_1", type: "checkout.session.completed" }),
  JSON.stringify({ id: "evt_1", type: "checkout.session.completed", data: [] }),
  JSON.stringify({ id: "evt_1", type: "checkout.session.completed", data: "x" }),
  evt("invoice.paid", { id: "in_1", parent: { subscription_details: { subscription: "sub_1", metadata: { orgId: "org-pay", planCode: "PRO" } } } }),
  evt("invoice.paid", { id: "in_1", subscription_details: { subscription: "sub_1", metadata: { orgId: "org-pay", planCode: "PRO" } } }),
  evt("invoice.paid", { id: "in_1", parent: { subscription_details: null }, subscription_details: { subscription: "sub_old", metadata: { orgId: "o", planCode: "BUSINESS" } } }),
  evt("invoice.paid", { id: "in_1", parent: { subscription_details: false }, subscription_details: { subscription: "sub_old", metadata: { orgId: "o" } }, subscription: "sub_top" }),
  evt("invoice.paid", { id: "in_1", parent: { subscription_details: "" }, subscription_details: { subscription: "sub_old" } }),
  evt("invoice.paid", { id: "in_1", parent: { subscription_details: 0 }, subscription_details: { subscription: "sub_old" } }),
  evt("invoice.paid", { id: "in_1", parent: null, subscription_details: { subscription: "sub_old", metadata: { orgId: "o", planCode: "PRO" } } }),
  evt("invoice.paid", { id: "in_1", subscription: "sub_top" }),
  evt("invoice.paid", { id: "in_1", subscription: { id: "sub_expanded" } }),
  evt("invoice.paid", { id: "in_1", parent: { subscription_details: { subscription: { id: "sub_x" } } }, subscription: "sub_top" }),
  evt("invoice.paid", { id: "in_1" }),
  evt("invoice.paid", { parent: { subscription_details: { subscription: "sub_1", metadata: { orgId: "o", planCode: "PRO" } } } }),
  evt("invoice.paid", { id: "in_1", parent: { subscription_details: { subscription: "sub_1", metadata: "x" } } }),
  evt("customer.subscription.deleted", { id: "sub_1", metadata: { orgId: "org-pay" } }),
  evt("customer.subscription.deleted", { id: "sub_1" }),
  evt("customer.subscription.deleted", {}),
  evt("customer.subscription.deleted", { id: 5, metadata: { orgId: ["org"] } }),
  evt("charge.refunded", {}),
  evt("invoice.payment_succeeded", { id: "in_1", subscription: "sub_1" }),
  evt("Checkout.Session.Completed", session()),
  JSON.stringify({ type: "checkout.session.completed", data: { object: session() } }),
  JSON.stringify({ id: 42, type: "checkout.session.completed", data: { object: session() } }),
  JSON.stringify({ id: "evt_1", type: ["checkout.session.completed"], data: { object: session() } }),
  JSON.stringify({ id: "evt_1" }),
  '{"__proto__":{"id":"evt_proto"},"type":"charge.refunded"}',
  '{"id":"evt_1","type":"checkout.session.completed","data":{"object":{"mode":"payment","payment_status":"paid","metadata":{"__proto__":{"orgId":"x"},"orgId":"o"}}}}',
  "{}", "[]", '[{"id":"evt_1"}]', "5", '"evt"', "true", "null",
];
const outcome = (fn) => {
  try {
    return { result: show(fn()) };
  } catch (e) {
    return { throws: e instanceof Error ? e.constructor.name + ": " + e.message : String(e) };
  }
};
const stripeEvents = stripeBodies.map((text) => ({ body: text, ...outcome(() => payments.parseStripe(JSON.parse(text))) }));

const rzp = (event, payload) => JSON.stringify({ event, payload });
const order = { id: "order_1", amount_paid: 199900, currency: "INR", notes: { orgId: "org-rzp", packCode: "CREDITS_500" } };
const subscription = { id: "sub_r1", notes: { orgId: "org-rzp", planCode: "BUSINESS" } };
const payment = { id: "pay_1", amount: 199900, currency: "INR" };
const razorpayBodies = [
  rzp("order.paid", { payment: { entity: payment }, order: { entity: order } }),
  rzp("order.paid", { order: { entity: order } }),
  rzp("order.paid", { payment: { entity: { id: "" } }, order: { entity: order } }),
  rzp("order.paid", { payment: { entity: { id: 7 } }, order: { entity: { ...order, id: "" } } }),
  rzp("order.paid", { payment: { entity: payment }, order: { entity: { ...order, notes: undefined } } }),
  rzp("order.paid", { payment: { entity: payment }, order: { entity: { ...order, notes: [] } } }),
  rzp("order.paid", { payment: { entity: payment }, order: { entity: { ...order, amount_paid: "199900" } } }),
  rzp("order.paid", { payment: { entity: payment }, order: { entity: { ...order, amount_paid: undefined, amount: 199900 } } }),
  rzp("order.paid", { payment: { entity: payment }, order: { entity: { ...order, currency: "inr" } } }),
  rzp("order.paid", { payment: { entity: payment }, order: "x" }),
  rzp("order.paid", { payment: payment, order: order }),
  rzp("order.paid", null),
  rzp("order.paid", []),
  rzp("subscription.charged", { subscription: { entity: subscription }, payment: { entity: payment } }),
  rzp("subscription.charged", { subscription: { entity: subscription } }),
  rzp("subscription.charged", { subscription: { entity: { id: "sub_r1" } }, payment: { entity: payment } }),
  rzp("subscription.charged", { subscription: { entity: { notes: { orgId: "o", planCode: "PRO" } } }, payment: { entity: payment } }),
  rzp("subscription.cancelled", { subscription: { entity: subscription } }),
  rzp("subscription.completed", { subscription: { entity: subscription } }),
  rzp("subscription.halted", { subscription: { entity: subscription } }),
  rzp("subscription.cancelled", { subscription: { entity: { id: "sub_r1" } } }),
  rzp("subscription.cancelled", {}),
  rzp("subscription.paused", { subscription: { entity: subscription } }),
  rzp("subscription.pending", { subscription: { entity: subscription } }),
  rzp("subscription.activated", { subscription: { entity: subscription } }),
  rzp("payment.captured", { payment: { entity: payment } }),
  rzp("Order.Paid", { payment: { entity: payment }, order: { entity: order } }),
  JSON.stringify({ payload: { order: { entity: order } } }),
  JSON.stringify({ event: ["order.paid"], payload: { order: { entity: order } } }),
  "{}", "[]", "5", '"x"', "null",
];
const razorpayEventIds = ["evt_r1", "", "  evt_spaced  ", "evt_a, evt_b"];
const razorpayEvents = [];
razorpayBodies.forEach((text, n) => {
  const eventId = razorpayEventIds[n % razorpayEventIds.length];
  razorpayEvents.push({ body: text, eventId, ...outcome(() => payments.parseRazorpay(JSON.parse(text), eventId)) });
});

// ----------------------------------------------------------- checkout ---

// A local server for the timeout cases: it accepts the request and never answers,
// or answers with headers and then never finishes the body.
const sockets = new Set();
const hang = http.createServer((req, res) => {
  if (req.url === "/stall-body") {
    res.writeHead(200, { "content-type": "application/json", "content-length": "100" });
    res.write('{"id":"cs_partial"');
  }
});
hang.on("connection", (socket) => {
  sockets.add(socket);
  socket.on("close", () => sockets.delete(socket));
});
await new Promise((resolve) => hang.listen(0, "127.0.0.1", resolve));
const hangUrl = "http://127.0.0.1:" + hang.address().port;

const realFetch = globalThis.fetch;
const realTimeout = AbortSignal.timeout;
const realDateNow = Date.now;
const ENV_NAMES = [
  "STRIPE_SECRET_KEY", "BILLING_RETURN_URL", "RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_PLAN_PRO",
  "RAZORPAY_PLAN_BUSINESS", "RAZORPAY_PLAN_undefined",
];
const DATE_NOW = 1764927000123;

// `respond` is one of: { status, body, contentType } (a canned gateway answer),
// { network: true } (sent to a closed local port), { timeout: true } (sent to
// the local server that never answers, with a short timeout),
// { stallBody: true } (headers arrive, the body never finishes).
async function checkoutCase(label, { provider, packCode, planCode, orgId = "org-co", env = {}, respond = { status: 200, body: "{}" } }) {
  for (const name of ENV_NAMES) delete process.env[name];
  Object.assign(process.env, env);
  const item = collab.checkoutItem(packCode, planCode);
  let request = null;
  Date.now = () => DATE_NOW;
  globalThis.fetch = async (url, init) => {
    request = { url: String(url), method: init.method, headers: { ...init.headers }, body: String(init.body) };
    if (respond.network) return realFetch("http://127.0.0.1:9/", { method: "POST", signal: init.signal });
    if (respond.timeout) return realFetch(hangUrl + "/never", { method: "POST", signal: init.signal });
    if (respond.stallBody) return realFetch(hangUrl + "/stall-body", { method: "GET", signal: init.signal });
    return new Response(respond.body, {
      status: respond.status,
      headers: respond.contentType === null ? {} : { "content-type": respond.contentType ?? "application/json" },
    });
  };
  if (respond.timeout || respond.stallBody) AbortSignal.timeout = () => realTimeout.call(AbortSignal, 200);
  let result;
  try {
    const run = provider === "stripe" ? payments.stripeCheckout : payments.razorpayCheckout;
    result = { result: show(await run(orgId, item)) };
  } catch (e) {
    result = { status: e.status ?? null, message: e.message };
  } finally {
    globalThis.fetch = realFetch;
    AbortSignal.timeout = realTimeout;
    Date.now = realDateNow;
    for (const name of ENV_NAMES) delete process.env[name];
  }
  return { label, provider, packCode: packCode ?? null, planCode: planCode ?? null, orgId, env, respond, request, ...result };
}

const STRIPE = { STRIPE_SECRET_KEY: "sk_test_fake" };
const RAZORPAY = { RAZORPAY_KEY_ID: "rzp_test_fake", RAZORPAY_KEY_SECRET: "rzp_secret_fake" };
const stripeSession = { status: 200, body: JSON.stringify({ id: "cs_test_1", url: "https://checkout.stripe.com/c/pay/cs_test_1", object: "checkout.session" }) };
const rzpOrder = { status: 200, body: JSON.stringify({ id: "order_1", amount: 199900, currency: "INR", receipt: "x" }) };
const rzpSub = { status: 200, body: JSON.stringify({ id: "sub_1", short_url: "https://rzp.io/i/abc", status: "created" }) };
const checkouts = [];
const add = async (label, args) => checkouts.push(await checkoutCase(label, args));

await add("stripe pack", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: stripeSession });
await add("stripe pack 500", { provider: "stripe", packCode: "CREDITS_500", env: STRIPE, respond: stripeSession });
await add("stripe plan PRO", { provider: "stripe", planCode: "PRO", env: STRIPE, respond: stripeSession });
await add("stripe plan BUSINESS, return URL trimmed", { provider: "stripe", planCode: "BUSINESS", env: { ...STRIPE, BILLING_RETURN_URL: "  https://app.example.com/billing \n" }, respond: stripeSession });
await add("stripe, return URL that needs encoding", { provider: "stripe", packCode: "CREDITS_100", env: { ...STRIPE, BILLING_RETURN_URL: "https://x.test/a b/~c*d?e=f&g=h+i;\u00fc" }, respond: stripeSession });
await add("stripe, return URL of spaces uses the default", { provider: "stripe", packCode: "CREDITS_100", env: { ...STRIPE, BILLING_RETURN_URL: "   " }, respond: stripeSession });
await add("stripe, key trimmed", { provider: "stripe", packCode: "CREDITS_100", env: { STRIPE_SECRET_KEY: "\u00a0sk_test_fake\t" }, respond: stripeSession });
await add("stripe, no key", { provider: "stripe", packCode: "CREDITS_100" });
await add("stripe, key of spaces", { provider: "stripe", packCode: "CREDITS_100", env: { STRIPE_SECRET_KEY: "   " } });
await add("stripe, inherited pack name constructor", { provider: "stripe", packCode: "constructor", env: STRIPE, respond: stripeSession });
await add("stripe, inherited pack name __proto__", { provider: "stripe", packCode: "__proto__", env: STRIPE, respond: stripeSession });
await add("stripe, inherited plan name toString", { provider: "stripe", planCode: "toString", env: STRIPE, respond: stripeSession });
await add("stripe refuses with error.message", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 401, body: JSON.stringify({ error: { message: "Invalid API Key provided: sk_test_****fake", type: "invalid_request_error" } }) } });
await add("stripe refuses, empty message falls back to description", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 400, body: JSON.stringify({ error: { message: "", description: "desc" } }) } });
await add("stripe refuses, null message", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 400, body: JSON.stringify({ error: { message: null, description: "desc" } }) } });
await add("stripe refuses, numeric message", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 400, body: JSON.stringify({ error: { message: 123, description: "desc" } }) } });
await add("stripe refuses, error is a string", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 500, body: JSON.stringify({ error: "boom" }) } });
await add("stripe refuses, not JSON", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 503, body: "<html>down</html>", contentType: "text/html" } });
await add("stripe refuses, empty body", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 429, body: "", contentType: null } });
await add("stripe refuses with 3xx", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 304, body: null, contentType: null } });
await add("stripe answers 201", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 201, body: JSON.stringify({ id: "cs_2", url: "u" }) } });
await add("stripe answers non-JSON 200", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 200, body: "ok", contentType: "text/plain" } });
await add("stripe answers a JSON array", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 200, body: '[{"id":"cs_3"}]' } });
await add("stripe answers non-string fields", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 200, body: '{"id":5,"url":null}' } });
await add("stripe answers JSON with a BOM", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 200, body: '\ufeff{"id":"cs_bom","url":"u"}' } });
await add("stripe answers NaN (not JSON)", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { status: 200, body: '{"id":"cs_nan","n":NaN}' } });
await add("stripe unreachable", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { network: true } });
await add("stripe times out", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { timeout: true } });
await add("stripe body never finishes", { provider: "stripe", packCode: "CREDITS_100", env: STRIPE, respond: { stallBody: true } });
await add("razorpay pack", { provider: "razorpay", packCode: "CREDITS_500", env: RAZORPAY, respond: rzpOrder });
await add("razorpay pack, long org id cut to 40 characters", { provider: "razorpay", packCode: "CREDITS_100", orgId: "org_" + "x".repeat(60), env: RAZORPAY, respond: rzpOrder });
await add("razorpay pack, amount not a number", { provider: "razorpay", packCode: "CREDITS_100", env: RAZORPAY, respond: { status: 200, body: '{"id":"order_2","amount":"49900","currency":5}' } });
await add("razorpay pack, empty answer", { provider: "razorpay", packCode: "CREDITS_100", env: RAZORPAY, respond: { status: 200, body: "" } });
await add("razorpay pack, inherited name constructor", { provider: "razorpay", packCode: "constructor", env: RAZORPAY, respond: rzpOrder });
await add("razorpay keys trimmed", { provider: "razorpay", packCode: "CREDITS_100", env: { RAZORPAY_KEY_ID: " rzp_test_fake ", RAZORPAY_KEY_SECRET: "\tsecret\u00e9 " }, respond: rzpOrder });
await add("razorpay, no key id", { provider: "razorpay", packCode: "CREDITS_100", env: { RAZORPAY_KEY_SECRET: "s" } });
await add("razorpay, no key secret", { provider: "razorpay", planCode: "PRO", env: { RAZORPAY_KEY_ID: "k", RAZORPAY_PLAN_PRO: "plan_1" } });
await add("razorpay, key secret of spaces", { provider: "razorpay", packCode: "CREDITS_100", env: { RAZORPAY_KEY_ID: "k", RAZORPAY_KEY_SECRET: "  " } });
await add("razorpay plan PRO", { provider: "razorpay", planCode: "PRO", env: { ...RAZORPAY, RAZORPAY_PLAN_PRO: "plan_pro_1" }, respond: rzpSub });
await add("razorpay plan BUSINESS, plan id trimmed", { provider: "razorpay", planCode: "BUSINESS", env: { ...RAZORPAY, RAZORPAY_PLAN_BUSINESS: " plan_biz_1 " }, respond: rzpSub });
await add("razorpay plan without its plan id", { provider: "razorpay", planCode: "BUSINESS", env: { ...RAZORPAY, RAZORPAY_PLAN_PRO: "plan_pro_1" } });
await add("razorpay plan id of spaces", { provider: "razorpay", planCode: "PRO", env: { ...RAZORPAY, RAZORPAY_PLAN_PRO: "  " } });
await add("razorpay, inherited plan name valueOf", { provider: "razorpay", planCode: "valueOf", env: RAZORPAY });
await add("razorpay refuses with error.description", { provider: "razorpay", packCode: "CREDITS_100", env: RAZORPAY, respond: { status: 400, body: JSON.stringify({ error: { code: "BAD_REQUEST_ERROR", description: "The amount must be atleast INR 1.00", source: "business" } }) } });
await add("razorpay refuses, 401 without body", { provider: "razorpay", planCode: "PRO", env: { ...RAZORPAY, RAZORPAY_PLAN_PRO: "plan_pro_1" }, respond: { status: 401, body: "", contentType: null } });
await add("razorpay unreachable", { provider: "razorpay", packCode: "CREDITS_100", env: RAZORPAY, respond: { network: true } });
await add("razorpay times out", { provider: "razorpay", planCode: "PRO", env: { ...RAZORPAY, RAZORPAY_PLAN_PRO: "plan_pro_1" }, respond: { timeout: true } });

for (const socket of sockets) socket.destroy();
await new Promise((resolve) => hang.close(resolve));

const data = {
  generatedBy: "backend/tools/dump_payments_fixtures.mjs",
  numbers, utf8, json: jsonCases, webhookSecrets,
  verifyStripe: stripeCases, verifyRazorpay: razorpayCases,
  parseStripe: stripeEvents, parseRazorpay: razorpayEvents,
  checkout: { dateNow: DATE_NOW, cases: checkouts },
};
writeFileSync(join(outDir, "payments.json"), JSON.stringify(data, null, 2) + "\n");
