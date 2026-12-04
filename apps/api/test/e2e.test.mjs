// End-to-end tests against a real Postgres. They use their own schema
// (api_test), which is dropped and re-migrated on every run.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import path from "node:path";
import http from "node:http";
import net from "node:net";
import { createHmac } from "node:crypto";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const base = process.env.TEST_DATABASE_URL ?? "postgresql://packforge:packforge@localhost:5432/packforge";
process.env.DATABASE_URL = base + "?schema=api_test";
process.env.AUTH_MODE = "dev-headers";
process.env.ADMIN_USER_IDS = "admin1";
delete process.env.REGISTRY_LOOKUP;
delete process.env.NODE_ENV;
// B10 integrations start off; the tests below switch them on one at a time.
for (const k of Object.keys(process.env)) if (/^(STRIPE_|RAZORPAY_|S3_|SENTRY_|QUEUE_)/.test(k) || k === "REDIS_URL") delete process.env[k];

let app, url;

before(async () => {
  const require = createRequire(path.join(root, "package.json"));
  const { PrismaClient } = require("@prisma/client");
  const db = new PrismaClient();
  await db.$executeRawUnsafe("DROP SCHEMA IF EXISTS api_test CASCADE");
  await db.$disconnect();
  execFileSync(process.execPath, [require.resolve("prisma/build/index.js"), "migrate", "deploy"], { cwd: root, env: process.env, stdio: "pipe" });
  const { createApp } = await import("../dist/app.js");
  app = await createApp();
  await app.listen(0);
  url = "http://127.0.0.1:" + app.getHttpServer().address().port;
});
after(async () => { await app?.close(); });

const who = (userId, orgId, role) => ({ "x-user-id": userId, "x-org-id": orgId, ...(role ? { "x-role": role } : {}) });
async function call(method, route, headers, body) {
  const res = await fetch(url + route, {
    method, headers: { ...(headers ?? {}), ...(body === undefined ? {} : { "content-type": "application/json" }) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  return { status: res.status, data };
}
const get = (r, h) => call("GET", r, h);
const post = (r, h, b) => call("POST", r, h, b ?? {});

const T = (id, role, text, y) => ({ id, role, text, x: 10, y, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" });
const PANELS = [{
  panelId: "back",
  graphics: [{ id: "bc1", kind: "barcode", svg: "", source: "engine", digits: "8901234567890" }],
  texts: [
    T("t1", "net-quantity", "Net Qty: 100 g", 10), T("t2", "mrp", "MRP Rs. 299 incl. of all taxes", 20),
    T("t3", "manufacturer", "Mfd by ACME", 30), T("t4", "consumer-care", "care@acme.in", 40),
    T("t5", "country-of-origin", "Origin: India", 50), T("t6", "fssai-license", "FSSAI Lic. No. 10012345678901", 60),
    T("t7", "veg-mark", "[Veg]", 70), T("t8", "ingredients", "Ingredients: ...", 80),
  ],
  finishes: [{ id: "f1", kind: "foil", path: "M0 0 L10 10" }],
}];
const COMPLIANCE = { category: "food", channel: "retail_shelf", hasNutritionPanel: true, barcode: { symbology: "EAN13", value: "8901234567890", heightMm: 12, magnification: 1 } };
const STE = { templateCode: "STE", params: { L: 90, W: 40, H: 150 }, substrate: "SBS", gsm: 350 };

// Creates a project and a design with one content version. Returns ids and hashes.
async function makeDesign(h) {
  const p = await post("/projects", h, { name: "Masala box" });
  assert.equal(p.status, 201, JSON.stringify(p.data));
  const d = await post("/projects/" + p.data.id + "/designs", h, STE);
  assert.equal(d.status, 201, JSON.stringify(d.data));
  const v1 = d.data.document.versionHash;
  const v = await post("/designs/" + d.data.id + "/versions", h, { parentVersionHash: v1, panels: PANELS });
  assert.equal(v.status, 201, JSON.stringify(v.data));
  return { projectId: p.data.id, designId: d.data.id, v1, v2: v.data.document.versionHash };
}

test("health is public; everything else needs auth", async () => {
  assert.deepEqual((await get("/health")).data, { status: "ok", db: "ok" });
  assert.equal((await get("/templates")).status, 200);
  assert.equal((await get("/projects")).status, 401);
  assert.equal((await get("/projects", who("u-a", "org-a", "Boss"))).status, 401);
});

test("dev-header auth is refused when not enabled and in production", async () => {
  process.env.AUTH_MODE = "";
  const off = await get("/projects", who("u-a", "org-a"));
  process.env.AUTH_MODE = "dev-headers";
  process.env.NODE_ENV = "production";
  const prod = await get("/projects", who("u-a", "org-a"));
  delete process.env.NODE_ENV;
  assert.equal(off.status, 401);
  assert.match(off.data.message, /authentication is not configured/);
  assert.equal(prod.status, 401);
});

test("catalog, dieline and cost endpoints wrap the packages", async () => {
  const h = who("u-cat", "org-cat");
  const templates = (await get("/templates")).data;
  assert.ok(templates.some(t => t.code === "STE"));
  const inst = await post("/dielines/instantiate", h, { templateCode: "STE", params: STE.params });
  assert.equal(inst.status, 200);
  assert.ok(inst.data.graph.panels.length > 0);
  assert.match(inst.data.graphHash, /^[0-9a-f]+$/);
  assert.equal((await post("/dielines/instantiate", h, { templateCode: "NOPE", params: {} })).status, 422);
  assert.equal((await post("/dielines/instantiate", h, { templateCode: "STE" })).status, 400);
  const cost = await post("/cost/estimate", h, { ...STE, colors: 4, finishes: ["foil"], qtyTiers: [100, 1000] });
  assert.equal(cost.status, 200);
  assert.equal(cost.data.tiers.length, 2);
  assert.ok(cost.data.tiers[0].unitPriceInr > cost.data.tiers[1].unitPriceInr);
});

test("AI directions spend credits and stop at zero with 402", async () => {
  const h = who("u-ai", "org-ai");
  const body = { productName: "Chai", category: "food", minimalism: 50 };
  const balances = [];
  for (let i = 0; i < 3; i++) {
    const r = await post("/ai/directions", h, body);
    assert.equal(r.status, 200, JSON.stringify(r.data));
    assert.equal(r.data.provider, "mock-procedural-v1");
    assert.equal(r.data.directions.length, 6);
    balances.push(r.data.creditsRemaining);
  }
  assert.deepEqual(balances, [20, 10, 0]);
  assert.equal((await post("/ai/directions", h, body)).status, 402);
  const ledger = (await get("/billing/ledger", h)).data;
  assert.equal(ledger.length, 4);
  assert.equal(ledger.at(-1).balanceAfter, 0);
  assert.equal((await post("/ai/directions", who("u-ai-view", "org-ai", "Viewer"), body)).status, 403);
});

test("design versions are append-only and guarded against stale parents", async () => {
  const h = who("u-d", "org-d");
  const d = await makeDesign(h);
  const stale = await post("/designs/" + d.designId + "/versions", h, { parentVersionHash: d.v1, panels: [] });
  assert.equal(stale.status, 409);
  const bad = await post("/designs/" + d.designId + "/versions", h, { parentVersionHash: d.v2, panels: [{ panelId: "no-such-panel" }] });
  assert.equal(bad.status, 422);
  const versions = (await get("/designs/" + d.designId + "/versions", h)).data;
  assert.deepEqual(versions.map(v => v.version), [1, 2]);
  const head = (await get("/designs/" + d.designId, h)).data;
  assert.equal(head.document.versionHash, d.v2);
  assert.equal(head.document.parentVersionHash, d.v1);
  const diff = await get("/designs/" + d.designId + "/diff?from=" + d.v1 + "&to=" + d.v2, h);
  assert.equal(diff.status, 200);
  // another org cannot see it
  assert.equal((await get("/designs/" + d.designId, who("u-x", "org-x"))).status, 404);
});

test("export gate: compliance approval + preflight, and PDF/X-4 via the prepress service", async () => {
  const h = who("u-e", "org-e");
  const d = await makeDesign(h);
  const ex = kind => post("/designs/" + d.designId + "/exports", h, { kind });

  assert.equal((await ex("PDF_X4")).status, 501);
  const locked = await ex("DXF");
  assert.equal(locked.status, 409);
  assert.match(locked.data.message, /no approved compliance report/);

  // The empty first version has BLOCKER findings, so it cannot be approved.
  const empty = await post("/designs/" + d.designId + "/compliance", h, { ...COMPLIANCE, designVersionHash: d.v1 });
  assert.equal(empty.status, 201);
  assert.ok(empty.data.report.findings.some(f => f.severity === "BLOCKER"));
  assert.equal((await post("/compliance/" + empty.data.id + "/approve", h)).status, 409);

  const rep = await post("/designs/" + d.designId + "/compliance", h, COMPLIANCE);
  assert.equal(rep.status, 201);
  assert.equal(rep.data.designVersionHash, d.v2);
  assert.equal(rep.data.report.findings.filter(f => f.severity === "BLOCKER").length, 0, JSON.stringify(rep.data.report.findings));
  assert.equal((await post("/compliance/" + rep.data.id + "/approve", who("u-e-view", "org-e", "Viewer"))).status, 403);
  assert.equal((await post("/compliance/" + rep.data.id + "/approve", who("u-x", "org-x"))).status, 404);
  const ok = await post("/compliance/" + rep.data.id + "/approve", h);
  assert.equal(ok.status, 200, JSON.stringify(ok.data));
  assert.equal(ok.data.report.approvedByUserId, "u-e");
  assert.equal((await post("/compliance/" + rep.data.id + "/approve", h)).status, 409);

  const noPre = await ex("DXF");
  assert.equal(noPre.status, 409);
  assert.match(noPre.data.message, /preflight has not been run/);
  const pre = await post("/designs/" + d.designId + "/preflight", h);
  assert.equal(pre.status, 201);
  assert.equal(pre.data.report.overallPass, true, JSON.stringify(pre.data.report.checks));
  assert.ok(pre.data.report.checks.some(c => c.state === "NOT_RUN"));

  const dxf = await ex("DXF");
  assert.equal(dxf.status, 201, JSON.stringify(dxf.data));
  assert.equal(dxf.data.designVersionHash, d.v2);
  assert.ok(dxf.data.content.includes("ENTITIES"));
  assert.equal(dxf.data.creditsRemaining, 25);
  const svg = await ex("SVG");
  assert.equal(svg.data.watermarked, true);
  assert.ok(svg.data.content.includes("PackForge Free plan"));
  const pdf = await ex("PROOF_PDF");
  assert.equal(pdf.status, 201);
  assert.equal(Buffer.from(pdf.data.content, "base64").subarray(0, 5).toString(), "%PDF-");
  assert.equal((await ex("CF2")).status, 201);
  assert.equal((await get("/billing", h)).data.credits, 10);
  assert.equal((await ex("PDF_X4")).status, 501);

  // PDF/X-4 goes through the prepress service; failures there are surfaced and cost nothing.
  let mode = "ok", received = null;
  const prepress = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", c => chunks.push(c));
    req.on("end", () => {
      received = { url: req.url, body: Buffer.concat(chunks).toString("latin1") };
      if (mode === "down") { res.writeHead(503); res.end("ICC profile missing"); return; }
      const headers = { "content-type": "application/pdf", "x-output-intent": "FOGRA39", "x-press-standard": "true" };
      if (mode === "ok") headers["x-pdfx-version"] = "PDF/X-4";
      res.writeHead(200, headers);
      res.end("%PDF-1.6 converted");
    });
  });
  await new Promise(r => prepress.listen(0, "127.0.0.1", r));
  process.env.PREPRESS_URL = "http://127.0.0.1:" + prepress.address().port + "/";
  try {
    const x4 = await ex("PDF_X4");
    assert.equal(x4.status, 201, JSON.stringify(x4.data));
    assert.equal(Buffer.from(x4.data.content, "base64").toString(), "%PDF-1.6 converted");
    assert.deepEqual(x4.data.pdfx, { outputIntent: "FOGRA39", pressStandard: true });
    assert.match(x4.data.filename, /-pdfx4\.pdf$/);
    assert.match(received.url, /^\/pdfx\?profile=generic-fogra39&title=/);
    assert.ok(received.body.includes("%PDF-"), "the proof PDF is uploaded");
    mode = "down";
    const down = await ex("PDF_X4");
    assert.equal(down.status, 503);
    assert.match(down.data.message, /ICC profile missing/);
    mode = "unmarked";
    assert.equal((await ex("PDF_X4")).status, 502);
    assert.equal((await get("/billing", h)).data.credits, 5);
  } finally {
    delete process.env.PREPRESS_URL;
    prepress.close();
  }

  // A new version is locked again until it gets its own approval.
  const v3 = await post("/designs/" + d.designId + "/versions", h, { parentVersionHash: d.v2, panels: PANELS, params: { L: 95, W: 40, H: 150 } });
  assert.equal(v3.status, 201, JSON.stringify(v3.data));
  assert.equal((await ex("DXF")).status, 409);
});

test("review trail: comments, approvals, Viewer cannot approve", async () => {
  const h = who("u-r", "org-r");
  const d = await makeDesign(h);
  const c = await post("/designs/" + d.designId + "/comments", h, { designVersionHash: d.v2, body: "Logo too small @priya", anchor: { kind: "panel2d", panelId: "back", x: 5, y: 5 } });
  assert.equal(c.status, 201, JSON.stringify(c.data));
  assert.deepEqual(c.data.mentions, ["priya"]);
  const r = await post("/comments/" + c.data.id + "/resolve", h);
  assert.equal(r.data.status, "resolved");
  const viewer = who("u-r-view", "org-r", "Viewer");
  assert.equal((await post("/designs/" + d.designId + "/approvals", viewer, { designVersionHash: d.v2, decision: "approved" })).status, 403);
  assert.equal((await post("/designs/" + d.designId + "/approvals", h, { designVersionHash: d.v2, decision: "changes-requested" })).status, 201);
  assert.equal((await post("/designs/" + d.designId + "/approvals", h, { designVersionHash: d.v2, decision: "approved" })).status, 201);
  const trail = (await get("/designs/" + d.designId + "/approvals", viewer)).data;
  assert.equal(trail.trail.length, 2);
  assert.equal(trail.headDecision, "approved");
});

test("reorder forks a new head from a pinned version", async () => {
  const h = who("u-o", "org-o");
  const d = await makeDesign(h);
  const re = await post("/designs/" + d.designId + "/reorder", h, { pinnedVersionHash: d.v1, qty: 5000 });
  assert.equal(re.status, 201, JSON.stringify(re.data));
  assert.equal(re.data.document.version, 3);
  assert.notEqual(re.data.document.versionHash, d.v1);
  assert.deepEqual(re.data.document.panels, []);
  assert.equal((await post("/designs/" + d.designId + "/reorder", h, { pinnedVersionHash: "nope", qty: 1 })).status, 404);
  assert.deepEqual((await get("/designs/" + d.designId + "/versions", h)).data.map(v => v.version), [1, 2, 3]);
});

test("FREE plan allows 3 projects, then 402", async () => {
  const h = who("u-p", "org-p");
  for (let i = 0; i < 3; i++) assert.equal((await post("/projects", h, { name: "P" + i })).status, 201);
  assert.equal((await post("/projects", h, { name: "P4" })).status, 402);
});

const FACTORY = {
  legalName: "Capital Cartons Pvt Ltd", gstin: "07AAECC1234E1Z5", udyamReg: "UDYAM-DL-09-0012345",
  location: { lat: 28.61, lng: 77.21, city: "New Delhi", state: "Delhi" }, processes: ["offset", "digital"],
  substrates: ["SBS", "KRAFT"], maxSheetSizeMm: { w: 720, h: 1020 }, minQty: 500, certifications: ["ISO-9001"],
  finishes: ["foil", "spot-uv"], leadTimeDays: 12, capacityPerMonth: 400000, dielineFamilies: ["tuck-end"],
};
const MATCH = { process: "offset", substrate: "SBS", sheetW: 500, sheetH: 700, qty: 1000, dielineFamily: "tuck-end" };

test("marketplace: verify needs both gates, then RFQ -> quote -> sample -> order -> escrow", async () => {
  const buyer = who("u-b", "org-b"), fac = who("u-f", "org-f"), admin = who("admin1", "org-platform"), other = who("u-z", "org-z");

  assert.equal((await post("/factories", fac, { ...FACTORY, gstin: "BAD" })).status, 422);
  const f = await post("/factories", fac, FACTORY);
  assert.equal(f.status, 201, JSON.stringify(f.data));
  assert.equal(f.data.status, "pending");
  assert.equal((await post("/factories", other, FACTORY)).status, 409);
  const fid = f.data.id;

  // B8: with no live registry lookup the factory cannot be verified.
  assert.equal((await post("/admin/factories/" + fid + "/verify", fac, { docsChecked: true })).status, 403);
  const refused = await post("/admin/factories/" + fid + "/verify", admin, { docsChecked: true });
  assert.equal(refused.status, 503);
  assert.equal(refused.data.registryLookup.state, "NOT_RUN");
  assert.deepEqual((await post("/match", buyer, MATCH)).data, []);
  assert.equal((await get("/factories", buyer)).data.length, 0);

  // The stub is ignored in production...
  process.env.REGISTRY_LOOKUP = "stub";
  const { registryLookup } = await import("../dist/registry.js");
  process.env.NODE_ENV = "production";
  const prodState = (await registryLookup().lookup(FACTORY)).state;
  delete process.env.NODE_ENV;
  assert.equal(prodState, "NOT_RUN");
  // ...and outside it the admin document check is still required.
  assert.equal((await post("/admin/factories/" + fid + "/verify", admin, { docsChecked: false })).status, 409);
  const ver = await post("/admin/factories/" + fid + "/verify", admin, { docsChecked: true });
  assert.equal(ver.status, 200, JSON.stringify(ver.data));
  assert.equal(ver.data.factory.status, "verified");
  assert.equal(ver.data.registryLookup.source, "stub");
  delete process.env.REGISTRY_LOOKUP;

  const m = await post("/match", buyer, { ...MATCH, near: { lat: 28.7, lng: 77.1, radiusKm: 100 } });
  assert.equal(m.status, 200);
  assert.equal(m.data.length, 1);
  assert.equal(m.data[0].eligible, true);
  assert.equal(typeof m.data[0].explanation, "string");

  const d = await makeDesign(buyer);
  const rfq = await post("/rfqs", buyer, { designId: d.designId, qty: 2000, deadlineIso: "2027-01-31T00:00:00.000Z" });
  assert.equal(rfq.status, 201, JSON.stringify(rfq.data));
  assert.equal(rfq.data.designVersionHash, d.v2);
  const rid = rfq.data.id;
  const quote = { factoryId: fid, unitPriceInr: 12.5, toolingCostInr: 4000, leadTimeDays: 14, sampleCostInr: 500, terms: "50% advance" };
  assert.equal((await post("/rfqs/" + rid + "/quotes", fac, quote)).status, 409); // not invited yet
  assert.equal((await post("/rfqs/" + rid + "/invite", buyer, { factoryIds: ["nope"] })).status, 422);
  assert.equal((await get("/rfqs/" + rid, fac)).status, 404);
  assert.equal((await post("/rfqs/" + rid + "/invite", buyer, { factoryIds: [fid] })).data.status, "invited");
  assert.equal((await get("/rfqs/" + rid, fac)).status, 200);
  assert.equal((await post("/rfqs/" + rid + "/quotes", other, quote)).status, 403);
  const q = await post("/rfqs/" + rid + "/quotes", fac, quote);
  assert.equal(q.status, 201, JSON.stringify(q.data));
  assert.equal((await post("/rfqs/" + rid + "/quotes", fac, quote)).status, 409);
  const qid = q.data.id;

  const s = await post("/quotes/" + qid + "/sample", buyer, { address: "12 MG Road, Pune" });
  assert.equal(s.status, 201, JSON.stringify(s.data));
  assert.equal((await post("/samples/" + s.data.id + "/deliver", buyer)).status, 409);
  assert.equal((await post("/samples/" + s.data.id + "/ship", buyer, { trackingCode: "TRK1" })).status, 403);
  assert.equal((await post("/samples/" + s.data.id + "/ship", fac, { trackingCode: "TRK1" })).data.status, "shipped");
  assert.equal((await post("/samples/" + s.data.id + "/deliver", buyer)).data.status, "delivered");

  assert.equal((await post("/quotes/" + qid + "/award", fac)).status, 404);
  const aw = await post("/quotes/" + qid + "/award", buyer);
  assert.equal(aw.status, 201, JSON.stringify(aw.data));
  assert.equal(aw.data.order.designVersionHash, d.v2);
  assert.equal(aw.data.order.commissionInr, 1250); // 5% of 12.5 x 2000
  assert.equal((await post("/quotes/" + qid + "/award", buyer)).status, 409);
  const oid = aw.data.order.id;

  const step = ms => post("/orders/" + oid + "/milestones", fac, { milestone: ms });
  assert.equal((await post("/orders/" + oid + "/escrow/release", buyer)).status, 409);
  assert.equal((await post("/orders/" + oid + "/escrow/fund", fac)).status, 404);
  assert.equal((await post("/orders/" + oid + "/escrow/fund", buyer)).data.escrowStatus, "funded");
  assert.equal((await post("/orders/" + oid + "/escrow/fund", buyer)).status, 409);
  assert.equal((await step("printing")).status, 409); // out of order
  assert.equal((await step("artwork-approved")).status, 200);
  assert.equal((await post("/orders/" + oid + "/milestones", buyer, { milestone: "plates-made" })).status, 403);
  assert.equal((await post("/orders/" + oid + "/escrow/release", buyer)).status, 409);
  for (const ms of ["plates-made", "printing", "finishing", "qc", "dispatched"]) assert.equal((await step(ms)).status, 200, ms);
  const rel = await post("/orders/" + oid + "/escrow/release", buyer);
  assert.equal(rel.data.escrowStatus, "released");
  assert.equal((await get("/orders/" + oid, fac)).data.milestonesCompleted.length, 6);
  assert.equal((await get("/orders/" + oid, other)).status, 404);

  const funnel = (await get("/analytics/funnel", buyer)).data;
  assert.deepEqual(funnel.counts, { projects: 1, designs: 1, exports: 0, rfqs: 1, quotes: 1, orders: 1 });
  const log = (await get("/audit", buyer)).data.map(e => e.action);
  for (const a of ["quote.award", "order.escrow.fund", "order.escrow.release"]) assert.ok(log.includes(a), a);
});

test("only a platform admin can grant credits", async () => {
  const h = who("u-g", "org-g");
  assert.equal((await get("/billing", h)).data.credits, 30);
  assert.equal((await post("/admin/orgs/org-g/credits", h, { amount: 100 })).status, 403);
  const g = await post("/admin/orgs/org-g/credits", who("admin1", "org-platform"), { amount: 100 });
  assert.equal(g.status, 200, JSON.stringify(g.data));
  assert.equal(g.data.credits, 130);
  assert.equal((await post("/admin/orgs/org-g/credits", who("admin1", "org-platform"), { amount: -5 })).status, 400);
});

// Clerk mode, verified without the network: the test signs session tokens with its own
// RSA key and gives the API the public half as CLERK_JWT_KEY.
test("AUTH_MODE=clerk verifies session tokens and maps org and role", async () => {
  const { generateKeyPairSync, createSign } = await import("node:crypto");
  const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const other = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const b64 = v => Buffer.from(JSON.stringify(v)).toString("base64url");
  const now = Math.floor(Date.now() / 1000);
  const sign = (claims, key = privateKey) => {
    const body = b64({ alg: "RS256", typ: "JWT", kid: "test", cat: "cl_B7d4PD111AAA" }) + "." + b64({ iss: "https://test.clerk.accounts.dev", sid: "sess_1", v: 2, iat: now - 5, nbf: now - 5, exp: now + 60, azp: "http://localhost:3000", ...claims });
    return body + "." + createSign("RSA-SHA256").update(body).sign(key).toString("base64url");
  };
  const bearer = t => ({ authorization: "Bearer " + t });
  process.env.AUTH_MODE = "clerk";
  process.env.CLERK_JWT_KEY = publicKey.export({ type: "spki", format: "pem" });
  process.env.CLERK_AUTHORIZED_PARTIES = "http://localhost:3000";
  delete process.env.CLERK_SECRET_KEY;
  try {
    assert.equal((await get("/health")).status, 200);
    assert.equal((await get("/me")).status, 401);
    assert.equal((await get("/me", who("u-x", "org-x"))).status, 401); // dev headers are ignored
    assert.equal((await get("/me", bearer("not-a-token"))).status, 401);
    assert.equal((await get("/me", bearer(sign({ sub: "user_a" }, other.privateKey)))).status, 401); // wrong key
    assert.equal((await get("/me", bearer(sign({ sub: "user_a", exp: now - 600 })))).status, 401); // expired
    assert.equal((await get("/me", bearer(sign({ sub: "user_a", azp: "https://evil.example" })))).status, 401);

    const admin = await get("/me", bearer(sign({ sub: "user_a", o: { id: "org_acme", rol: "admin", slg: "acme" } })));
    assert.equal(admin.status, 200, JSON.stringify(admin.data));
    assert.deepEqual(admin.data, { userId: "user_a", orgId: "org_acme", role: "Owner", isAdmin: false });
    assert.equal((await get("/billing", bearer(sign({ sub: "user_a", o: { id: "org_acme", rol: "admin" } })))).data.credits, 30);

    // A role change in Clerk takes effect on the next request.
    const member = bearer(sign({ sub: "user_a", o: { id: "org_acme", rol: "member" } }));
    assert.equal((await get("/me", member)).data.role, "Editor");
    const viewer = bearer(sign({ sub: "user_a", o: { id: "org_acme", rol: "some_custom_role" } }));
    assert.equal((await get("/me", viewer)).data.role, "Viewer");
    assert.equal((await post("/projects", viewer, { name: "nope" })).status, 403);

    // Version 1 claims, and no active organization (personal workspace).
    assert.deepEqual((await get("/me", bearer(sign({ sub: "user_b", v: 1, org_id: "org_acme", org_role: "org:member" })))).data,
      { userId: "user_b", orgId: "org_acme", role: "Editor", isAdmin: false });
    assert.deepEqual((await get("/me", bearer(sign({ sub: "user_c" })))).data, { userId: "user_c", orgId: "user_c", role: "Owner", isAdmin: false });
    // Switching organization moves the user and keeps data apart.
    const p = await post("/projects", bearer(sign({ sub: "user_c" })), { name: "personal" });
    assert.equal(p.status, 201, JSON.stringify(p.data));
    assert.equal((await get("/projects", bearer(sign({ sub: "user_c", o: { id: "org_acme", rol: "admin" } })))).data.length, 0);
    assert.equal((await get("/projects", bearer(sign({ sub: "user_c" })))).data.length, 1);

    delete process.env.CLERK_JWT_KEY;
    assert.equal((await get("/me", bearer(sign({ sub: "user_a" })))).status, 401); // no key configured
  } finally {
    process.env.AUTH_MODE = "dev-headers";
    delete process.env.CLERK_JWT_KEY;
    delete process.env.CLERK_AUTHORIZED_PARTIES;
  }
});

// ---------- B10: payment webhooks, job queue, S3 storage, Sentry ----------
async function rawPost(route, headers, raw) {
  const res = await fetch(url + route, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: raw });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  return { status: res.status, data };
}
const hmac = (secret, s) => createHmac("sha256", secret).update(s).digest("hex");
const STRIPE_SECRET = "whsec_test_e2e", RAZORPAY_SECRET = "rzp_test_whsecret";
function stripeSigned(event, { t = Math.floor(Date.now() / 1000), secret = STRIPE_SECRET } = {}) {
  const raw = JSON.stringify(event);
  return [raw, { "stripe-signature": "t=" + t + ",v1=" + hmac(secret, t + "." + raw) }];
}
function razorpaySigned(event, eventId, secret = RAZORPAY_SECRET) {
  const raw = JSON.stringify(event);
  return [raw, { "x-razorpay-signature": hmac(secret, raw), "x-razorpay-event-id": eventId }];
}
// Collects what the API sends to Sentry, so reporting is checked without a Sentry account.
async function sentryStub() {
  const bodies = [];
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", c => chunks.push(c));
    req.on("end", () => { bodies.push(Buffer.concat(chunks).toString("utf8")); res.writeHead(200).end("{}"); });
  });
  await new Promise(r => server.listen(0, "127.0.0.1", r));
  return { bodies, dsn: "http://publickey@127.0.0.1:" + server.address().port + "/1", close: () => new Promise(r => server.close(r)) };
}

test("Stripe webhooks: signature checked, replays idempotent, credits and plan updated", async () => {
  const h = who("u-pay", "org-pay");
  assert.equal((await get("/billing", h)).data.credits, 30);
  const pack = (id, extra = {}) => ({
    id, type: "checkout.session.completed",
    data: { object: { id: "cs_" + id, mode: "payment", payment_status: "paid", amount_total: 49900, currency: "inr", payment_intent: "pi_" + id, client_reference_id: "org-pay", metadata: { orgId: "org-pay", packCode: "CREDITS_100" }, ...extra } },
  });

  // Not configured: refused with 503 and reported to Sentry as a server-side problem.
  const sentry = await sentryStub();
  process.env.SENTRY_DSN = sentry.dsn;
  const Sentry = await import("@sentry/node");
  const { initSentry } = await import("../dist/sentry.js");
  try {
    assert.equal(initSentry("api-test"), true);
    const off = await rawPost("/webhooks/stripe", {}, JSON.stringify(pack("evt_off")));
    assert.equal(off.status, 503);
    assert.match(off.data.message, /STRIPE_WEBHOOK_SECRET/);
    assert.equal((await get("/projects")).status, 401);
    await Sentry.flush(5000);
    assert.ok(sentry.bodies.some(b => b.includes("STRIPE_WEBHOOK_SECRET")), "the 503 reached Sentry");
    assert.ok(!sentry.bodies.some(b => b.includes("x-user-id and x-org-id")), "4xx responses are not reported");
  } finally {
    await Sentry.close(2000);
    delete process.env.SENTRY_DSN;
    await sentry.close();
  }

  process.env.STRIPE_WEBHOOK_SECRET = STRIPE_SECRET;
  try {
    // Unsigned, wrongly signed, tampered and stale payloads are all refused with 400.
    const unsigned = await rawPost("/webhooks/stripe", {}, JSON.stringify(pack("evt_1")));
    assert.equal(unsigned.status, 400);
    assert.match(unsigned.data.message, /malformed Stripe-Signature/);
    const [raw1, sig1] = stripeSigned(pack("evt_1"));
    assert.equal((await rawPost("/webhooks/stripe", stripeSigned(pack("evt_1"), { secret: "whsec_wrong" })[1], raw1)).status, 400);
    assert.equal((await rawPost("/webhooks/stripe", sig1, raw1.replace("49900", "99900"))).status, 400);
    const stale = stripeSigned(pack("evt_1"), { t: Math.floor(Date.now() / 1000) - 600 });
    const staleRes = await rawPost("/webhooks/stripe", stale[1], stale[0]);
    assert.equal(staleRes.status, 400);
    assert.match(staleRes.data.message, /tolerance/);
    assert.equal((await get("/billing", h)).data.credits, 30, "nothing applied from refused payloads");

    // Signed: applied once. The same event again is a duplicate and changes nothing.
    const ok = await rawPost("/webhooks/stripe", sig1, raw1);
    assert.equal(ok.status, 200, JSON.stringify(ok.data));
    assert.equal(ok.data.outcome, "applied");
    assert.equal(ok.data.credits, 130);
    const again = await rawPost("/webhooks/stripe", stripeSigned(pack("evt_1"))[1], raw1);
    assert.equal(again.status, 200);
    assert.equal(again.data.duplicate, true);
    // Two deliveries racing each other still apply once.
    const [rawR, sigR] = stripeSigned(pack("evt_race"));
    const race = await Promise.all([rawPost("/webhooks/stripe", sigR, rawR), rawPost("/webhooks/stripe", sigR, rawR)]);
    assert.deepEqual(race.map(r => r.status), [200, 200]);
    assert.equal(race.filter(r => r.data.outcome === "applied").length, 1, JSON.stringify(race.map(r => r.data)));
    assert.equal((await get("/billing", h)).data.credits, 230);
    const ledger = (await get("/billing/ledger", h)).data;
    assert.deepEqual(ledger.filter(e => e.reason === "purchase").map(e => e.refId), ["pi_evt_1", "pi_evt_race"]);

    // Signed but wrong: the amount does not match the pack price. Recorded, no credits.
    const [rawBad, sigBad] = stripeSigned(pack("evt_bad", { amount_total: 100 }));
    const bad = await rawPost("/webhooks/stripe", sigBad, rawBad);
    assert.equal(bad.status, 200);
    assert.equal(bad.data.outcome, "rejected");
    assert.match(bad.data.reason, /price is 49900/);
    const ghost = stripeSigned(pack("evt_ghost", { metadata: { orgId: "org-nobody", packCode: "CREDITS_100" } }));
    assert.equal((await rawPost("/webhooks/stripe", ghost[1], ghost[0])).data.outcome, "rejected");

    // Subscriptions: invoice.paid sets the plan and grants its monthly credits.
    const invoice = (id, sub, planCode) => ({ id, type: "invoice.paid", data: { object: { id: "in_" + id, parent: { subscription_details: { subscription: sub, metadata: { orgId: "org-pay", planCode } } } } } });
    const [rawInv, sigInv] = stripeSigned(invoice("evt_inv1", "sub_1", "PRO"));
    const inv = await rawPost("/webhooks/stripe", sigInv, rawInv);
    assert.equal(inv.data.outcome, "applied", JSON.stringify(inv.data));
    let bill = (await get("/billing", h)).data;
    assert.equal(bill.planCode, "PRO");
    assert.equal(bill.subscriptionProvider, "stripe");
    assert.equal(bill.credits, 730);
    // Deleting some other subscription does not downgrade; deleting the active one does.
    const del = (id, sub) => stripeSigned({ id, type: "customer.subscription.deleted", data: { object: { id: sub, metadata: { orgId: "org-pay" } } } });
    const [rawOld, sigOld] = del("evt_del_old", "sub_old");
    assert.equal((await rawPost("/webhooks/stripe", sigOld, rawOld)).data.outcome, "ignored");
    assert.equal((await get("/billing", h)).data.planCode, "PRO");
    const [rawDel, sigDel] = del("evt_del", "sub_1");
    assert.equal((await rawPost("/webhooks/stripe", sigDel, rawDel)).data.outcome, "applied");
    bill = (await get("/billing", h)).data;
    assert.equal(bill.planCode, "FREE");
    assert.equal(bill.credits, 730, "credits already paid for are kept");

    const [rawOther, sigOther] = stripeSigned({ id: "evt_other", type: "charge.refunded", data: { object: {} } });
    assert.equal((await rawPost("/webhooks/stripe", sigOther, rawOther)).data.outcome, "ignored");
    const audit = (await get("/audit", h)).data;
    assert.ok(audit.some(a => a.action === "billing.plan_paid" && a.actorId === "webhook:stripe"));
  } finally {
    delete process.env.STRIPE_WEBHOOK_SECRET;
  }
});

test("Razorpay webhooks: signature checked, replays idempotent even under a new event id", async () => {
  const h = who("u-rzp", "org-rzp");
  assert.equal((await get("/billing", h)).data.credits, 30);
  const orderPaid = { event: "order.paid", payload: {
    payment: { entity: { id: "pay_1", amount: 199900, currency: "INR" } },
    order: { entity: { id: "order_1", amount_paid: 199900, currency: "INR", notes: { orgId: "org-rzp", packCode: "CREDITS_500" } } },
  } };
  const [raw, sig] = razorpaySigned(orderPaid, "evt_r1");
  assert.equal((await rawPost("/webhooks/razorpay", sig, raw)).status, 503);
  process.env.RAZORPAY_WEBHOOK_SECRET = RAZORPAY_SECRET;
  try {
    const unsigned = await rawPost("/webhooks/razorpay", { "x-razorpay-event-id": "evt_r1" }, raw);
    assert.equal(unsigned.status, 400);
    assert.match(unsigned.data.message, /missing X-Razorpay-Signature/);
    assert.equal((await rawPost("/webhooks/razorpay", razorpaySigned(orderPaid, "evt_r1", "wrong")[1], raw)).status, 400);
    assert.equal((await rawPost("/webhooks/razorpay", sig, raw.replace("CREDITS_500", "CREDITS_100"))).status, 400);
    assert.equal((await rawPost("/webhooks/razorpay", { "x-razorpay-signature": sig["x-razorpay-signature"] }, raw)).status, 400, "event id required");

    const ok = await rawPost("/webhooks/razorpay", sig, raw);
    assert.equal(ok.status, 200, JSON.stringify(ok.data));
    assert.equal(ok.data.outcome, "applied");
    assert.equal(ok.data.credits, 530);
    assert.equal((await rawPost("/webhooks/razorpay", sig, raw)).data.duplicate, true);
    // The event id header is not covered by the signature, so a replayed body under a new
    // id must still not pay twice: the payment id is unique too.
    const replay = await rawPost("/webhooks/razorpay", { ...sig, "x-razorpay-event-id": "evt_r1_forged" }, raw);
    assert.equal(replay.status, 200);
    assert.equal(replay.data.duplicate, true);
    assert.equal((await get("/billing", h)).data.credits, 530);

    const charged = { event: "subscription.charged", payload: {
      subscription: { entity: { id: "sub_r1", notes: { orgId: "org-rzp", planCode: "BUSINESS" } } },
      payment: { entity: { id: "pay_s1", amount: 999900, currency: "INR" } },
    } };
    const [rawS, sigS] = razorpaySigned(charged, "evt_r2");
    assert.equal((await rawPost("/webhooks/razorpay", sigS, rawS)).data.outcome, "applied");
    const bill = (await get("/billing", h)).data;
    assert.equal(bill.planCode, "BUSINESS");
    assert.equal(bill.subscriptionProvider, "razorpay");
    assert.equal(bill.credits, 2530);
    const [rawC, sigC] = razorpaySigned({ event: "subscription.cancelled", payload: { subscription: { entity: { id: "sub_r1", notes: { orgId: "org-rzp" } } } } }, "evt_r3");
    assert.equal((await rawPost("/webhooks/razorpay", sigC, rawC)).data.outcome, "applied");
    assert.equal((await get("/billing", h)).data.planCode, "FREE");
  } finally {
    delete process.env.RAZORPAY_WEBHOOK_SECRET;
  }
});

test("checkout: Owner only, validated, 501 without gateway keys", async () => {
  const h = who("u-co", "org-co");
  const packs = (await get("/billing", h)).data.creditPacks;
  assert.deepEqual(packs.map(p => p.code), ["CREDITS_100", "CREDITS_500"]);
  assert.equal((await post("/billing/checkout", who("u-co-ed", "org-co", "Editor"), { provider: "stripe", packCode: "CREDITS_100" })).status, 403);
  assert.equal((await post("/billing/checkout", h, { provider: "stripe" })).status, 422);
  assert.equal((await post("/billing/checkout", h, { provider: "stripe", planCode: "FREE" })).status, 422);
  assert.equal((await post("/billing/checkout", h, { provider: "paypal", packCode: "CREDITS_100" })).status, 400);
  const s = await post("/billing/checkout", h, { provider: "stripe", packCode: "CREDITS_100" });
  assert.equal(s.status, 501);
  assert.match(s.data.message, /STRIPE_SECRET_KEY/);
  assert.equal((await post("/billing/checkout", h, { provider: "razorpay", planCode: "PRO" })).status, 501);
});

// Needs the docker compose redis and s3 services; skipped when they are not running.
const REDIS = process.env.TEST_REDIS_URL ?? "redis://localhost:6380";
const S3 = process.env.TEST_S3_ENDPOINT ?? "http://localhost:9090";
const reachable = u => new Promise(res => {
  const { hostname, port } = new URL(u);
  const s = net.connect(Number(port), hostname, () => { s.end(); res(true); });
  s.on("error", () => res(false));
  s.setTimeout(1000, () => { s.destroy(); res(false); });
});
const queueUp = (await reachable(REDIS)) && (await reachable(S3));
// Own key prefix per run, so a dev API or worker on the same Redis never takes these jobs.
const QPREFIX = "pf-test-" + process.pid + "-" + Date.now();

test("job queue (BullMQ) and S3 storage for exports and renders", { skip: queueUp ? false : "redis or s3 not running (docker compose up -d redis s3)" }, async () => {
  Object.assign(process.env, {
    REDIS_URL: REDIS, QUEUE_PREFIX: QPREFIX, S3_BUCKET: "packforge-exports", S3_ENDPOINT: S3, S3_FORCE_PATH_STYLE: "true",
    S3_REGION: "us-east-1", S3_ACCESS_KEY_ID: "test", S3_SECRET_ACCESS_KEY: "test",
  });
  const { createApp } = await import("../dist/app.js");
  const queued = await createApp();
  await queued.listen(0);
  const qurl = "http://127.0.0.1:" + queued.getHttpServer().address().port;
  const q = async (method, route, headers, body) => {
    const res = await fetch(qurl + route, { method, headers: { ...headers, ...(body ? { "content-type": "application/json" } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}) });
    return { status: res.status, data: await res.json() };
  };
  const poll = async (jobId, h) => {
    for (let i = 0; i < 100; i++) {
      const s = await q("GET", "/jobs/" + jobId, h);
      if (s.data.state === "completed" || s.data.state === "failed") return s;
      await new Promise(r => setTimeout(r, 100));
    }
    throw new Error("job " + jobId + " did not finish");
  };
  try {
    const h = who("u-q", "org-q");
    const d = await makeDesign(h);
    const rep = await post("/designs/" + d.designId + "/compliance", h, COMPLIANCE);
    assert.equal((await post("/compliance/" + rep.data.id + "/approve", h)).status, 200);
    assert.equal((await post("/designs/" + d.designId + "/preflight", h)).status, 201);

    // Waiting export: same response as inline, plus the stored copy.
    const svg = await q("POST", "/designs/" + d.designId + "/exports", h, { kind: "SVG" });
    assert.equal(svg.status, 201, JSON.stringify(svg.data));
    assert.ok(svg.data.content.includes("PackForge Free plan"));
    assert.match(svg.data.storageKey, /^exports\/org-q\/.+\.svg$/);
    const stored = await fetch(svg.data.downloadUrl);
    assert.equal(stored.status, 200);
    assert.equal(await stored.text(), svg.data.content);

    // async: 202 and a job id; the result is fetched from /jobs/:id by the same org only.
    const pdf = await q("POST", "/designs/" + d.designId + "/exports", h, { kind: "PROOF_PDF", async: true });
    assert.equal(pdf.status, 202, JSON.stringify(pdf.data));
    assert.equal((await q("GET", "/jobs/" + pdf.data.jobId, who("u-q2", "org-q2"))).status, 404);
    const done = await poll(pdf.data.jobId, h);
    assert.equal(done.data.state, "completed", JSON.stringify(done.data));
    assert.equal(Buffer.from(done.data.result.content, "base64").subarray(0, 5).toString(), "%PDF-");
    const link = await q("GET", "/exports/" + done.data.result.id + "/download", h);
    assert.equal(link.status, 200);
    assert.equal(Buffer.from(await (await fetch(link.data.url)).arrayBuffer()).subarray(0, 5).toString(), "%PDF-");
    assert.equal((await q("GET", "/exports/" + done.data.result.id + "/download", who("u-q2", "org-q2"))).status, 404);

    // Artwork render job spends "render" credits (2). Balance: 30 - 5 - 5 = 20 before it.
    const direction = { id: "d1", name: "Bold", rationale: "r", minimalism: 40, seed: 7, palette: ["#112233", "#ffcc00"], motif: "geometric" };
    const art = await q("POST", "/ai/artwork", h, { direction, panelId: "front", role: "front", widthMm: 90, heightMm: 150, productName: "Masala", async: true });
    assert.equal(art.status, 202, JSON.stringify(art.data));
    const artDone = await poll(art.data.jobId, h);
    assert.equal(artDone.data.state, "completed", JSON.stringify(artDone.data));
    assert.ok(artDone.data.result.svg.includes("<svg"));
    assert.equal(artDone.data.result.creditsRemaining, 18);

    // A job that fails with an HTTP error keeps its status. Not enough credits: refused before queueing.
    const broke = who("u-q3", "org-q3");
    for (let i = 0; i < 3; i++) assert.equal((await q("POST", "/ai/directions", broke, { productName: "x", category: "food", minimalism: 50 })).status, 200);
    const refused = await q("POST", "/ai/artwork", broke, { direction, panelId: "front", role: "front", widthMm: 90, heightMm: 150, productName: "Masala" });
    assert.equal(refused.status, 402);
  } finally {
    await queued.close();
    for (const k of ["REDIS_URL", "QUEUE_PREFIX", "S3_BUCKET", "S3_ENDPOINT", "S3_FORCE_PATH_STYLE", "S3_REGION", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"]) delete process.env[k];
  }
});

test("without REDIS_URL renders run inline and /jobs is not available", async () => {
  const h = who("u-inline", "org-inline");
  const direction = { id: "d1", name: "Bold", rationale: "r", minimalism: 40, seed: 7, palette: ["#112233"], motif: "stripe" };
  const art = await post("/ai/artwork", h, { direction, panelId: "front", role: "front", widthMm: 90, heightMm: 150, productName: "Masala" });
  assert.equal(art.status, 201, JSON.stringify(art.data));
  assert.equal(art.data.creditsRemaining, 28);
  assert.equal((await get("/jobs/123", h)).status, 404);
  assert.equal((await post("/ai/artwork", who("u-inline-v", "org-inline", "Viewer"), { direction, panelId: "f", role: "f", widthMm: 1, heightMm: 1, productName: "x" })).status, 403);
});

// ---------- job progress socket (D68) ----------
// A WebSocket client that keeps every message and can wait for one matching a predicate.
function openSocket(httpUrl) {
  const ws = new WebSocket(httpUrl.replace(/^http/, "ws") + "/ws");
  const msgs = [];
  const waiters = [];
  ws.addEventListener("message", ev => {
    const m = JSON.parse(String(ev.data));
    msgs.push(m);
    for (const w of [...waiters]) if (w.pred(m)) { waiters.splice(waiters.indexOf(w), 1); w.res(m); }
  });
  const closed = new Promise(r => ws.addEventListener("close", ev => r(ev.code)));
  const opened = new Promise((res, rej) => { ws.addEventListener("open", res); ws.addEventListener("error", rej); });
  const next = (pred, ms = 20000) => {
    const hit = msgs.find(pred);
    if (hit) return Promise.resolve(hit);
    return new Promise((res, rej) => {
      waiters.push({ pred, res });
      setTimeout(() => rej(new Error("timed out; messages so far: " + JSON.stringify(msgs).slice(0, 2000))), ms).unref();
    });
  };
  return { ws, msgs, opened, closed, next, send: m => ws.send(JSON.stringify(m)) };
}

test("job socket: auth is required and inline mode has no jobs to follow", async () => {
  const anon = openSocket(url);
  await anon.opened;
  anon.send({ type: "subscribe", channel: "job:1" });
  assert.match((await anon.next(m => m.type === "error")).message, /authenticate first/);
  anon.send({ type: "auth", headers: { "x-user-id": "bad id!", "x-org-id": "o" } });
  assert.equal(await anon.closed, 4401);

  // Node clients can authenticate on the upgrade request itself. A subscribe sent at once
  // is handled after that auth, because messages are processed in order.
  const { WebSocket: WsClient } = createRequire(path.join(root, "package.json"))("ws");
  const viaHeaders = new WsClient(url.replace(/^http/, "ws") + "/ws", { headers: who("u-ws-h", "org-ws-h") });
  const got = [];
  viaHeaders.on("message", d => got.push(JSON.parse(String(d))));
  await new Promise((res, rej) => { viaHeaders.on("open", res); viaHeaders.on("error", rej); });
  viaHeaders.send(JSON.stringify({ type: "subscribe", channel: "job:7" }));
  for (let i = 0; i < 100 && got.length < 2; i++) await new Promise(r => setTimeout(r, 20));
  assert.deepEqual(got.map(m => m.type), ["ready", "error"]);
  assert.equal(got[0].orgId, "org-ws-h");
  assert.match(got[1].message, /REDIS_URL/);
  viaHeaders.close();

  // Other paths are refused with 404 at once, not left open until the server timeout.
  const t0 = Date.now();
  const refused = await new Promise(r => {
    const w = new WsClient(url.replace(/^http/, "ws") + "/not-ws");
    w.on("unexpected-response", (_req, res) => r(res.statusCode));
    w.on("error", e => r(e.message));
    w.on("open", () => r("open"));
  });
  assert.equal(refused, 404);
  assert.ok(Date.now() - t0 < 5000);

  const s = openSocket(url);
  await s.opened;
  s.send({ type: "auth", headers: who("u-ws", "org-ws") });
  assert.equal((await s.next(m => m.type === "ready")).orgId, "org-ws");
  s.send("not json");
  s.ws.send("{oops");
  assert.match((await s.next(m => m.type === "error" && /JSON/.test(m.message))).message, /JSON/);
  s.send({ type: "subscribe", channel: "design:1" });
  assert.match((await s.next(m => m.channel === "design:1")).message, /job:<id>/);
  s.send({ type: "subscribe", channel: "job:1" });
  assert.match((await s.next(m => m.channel === "job:1")).message, /REDIS_URL/);
  s.ws.close();
});

test("job progress over WebSocket, with the work done by a separate worker process", { skip: queueUp ? false : "redis or s3 not running (docker compose up -d redis s3)" }, async () => {
  const require = createRequire(path.join(root, "package.json"));
  const { NestFactory } = require("@nestjs/core");
  Object.assign(process.env, { REDIS_URL: REDIS, QUEUE_PREFIX: QPREFIX + "-ws", QUEUE_WORKER: "off", QUEUE_WAIT_MS: "300" });
  const { createApp, AppModule } = await import("../dist/app.js");
  const api = await createApp(); // serves HTTP and the socket, runs no jobs
  await api.listen(0);
  const aurl = "http://127.0.0.1:" + api.getHttpServer().address().port;
  const q = async (route, headers, body) => {
    const res = await fetch(aurl + route, { method: "POST", headers: { ...headers, "content-type": "application/json" }, body: JSON.stringify(body) });
    return { status: res.status, data: await res.json() };
  };
  let worker = null;
  const sockets = [];
  try {
    const h = who("u-ws2", "org-ws2");
    // Nothing consumes the queue yet: async answers 202, and a waiting request gives up after QUEUE_WAIT_MS.
    const dirs = await q("/ai/directions", h, { productName: "Chai", category: "food", minimalism: 30, async: true });
    assert.equal(dirs.status, 202, JSON.stringify(dirs.data));
    assert.equal(dirs.data.statusUrl, "/jobs/" + dirs.data.jobId);
    const direction = { id: "d1", name: "Bold", rationale: "r", minimalism: 40, seed: 7, palette: ["#112233"], motif: "organic" };
    const art = await q("/ai/artwork", h, { direction, panelId: "front", role: "front", widthMm: 90, heightMm: 150, productName: "Chai" });
    assert.equal(art.status, 202, JSON.stringify(art.data));

    const s = openSocket(aurl);
    const other = openSocket(aurl);
    sockets.push(s, other);
    await Promise.all([s.opened, other.opened]);
    s.send({ type: "auth", headers: h });
    other.send({ type: "auth", headers: who("u-ws3", "org-ws3") });
    await Promise.all([s.next(m => m.type === "ready"), other.next(m => m.type === "ready")]);
    const chDirs = "job:" + dirs.data.jobId, chArt = "job:" + art.data.jobId;
    s.send({ type: "subscribe", channel: chDirs });
    s.send({ type: "subscribe", channel: chArt });
    other.send({ type: "subscribe", channel: chDirs });
    assert.equal((await s.next(m => m.type === "snapshot" && m.channel === chDirs)).data.state, "waiting");
    assert.equal((await s.next(m => m.type === "snapshot" && m.channel === chArt)).data.state, "waiting");
    // Another org cannot follow the job, and learns nothing about it.
    assert.equal((await other.next(m => m.channel === chDirs)).message, "job not found");

    // The credit gate checks the balance when a job is queued; the job spends when it runs.
    // A FREE org (30 credits) can queue 4 direction sets (10 each) while nothing runs: the
    // fourth fails in the worker with 402, and the socket reports that status.
    const poor = who("u-ws4", "org-ws4");
    const poorIds = [];
    for (let i = 0; i < 4; i++) {
      const r = await q("/ai/directions", poor, { productName: "x", category: "food", minimalism: 50, baseSeed: i, async: true });
      assert.equal(r.status, 202, JSON.stringify(r.data));
      poorIds.push(r.data.jobId);
    }
    const p = openSocket(aurl);
    sockets.push(p);
    await p.opened;
    p.send({ type: "auth", headers: poor });
    await p.next(m => m.type === "ready");
    for (const id of poorIds) p.send({ type: "subscribe", channel: "job:" + id });

    // Start the worker: progress and the result arrive through Redis on the API's socket.
    delete process.env.QUEUE_WORKER;
    worker = await NestFactory.createApplicationContext(AppModule, { logger: ["error"] });
    const doneDirs = await s.next(m => m.channel === chDirs && (m.type === "completed" || m.type === "failed"));
    assert.equal(doneDirs.type, "completed", JSON.stringify(doneDirs));
    assert.equal(doneDirs.data.result.directions.length, 6);

    const doneArt = await s.next(m => m.channel === chArt && (m.type === "completed" || m.type === "failed"));
    assert.equal(doneArt.type, "completed", JSON.stringify(doneArt));
    assert.ok(doneArt.data.result.svg.includes("<svg"));
    // 30 credits, minus 10 for directions and 2 for artwork; the jobs may finish in either order.
    assert.equal(Math.min(doneDirs.data.result.creditsRemaining, doneArt.data.result.creditsRemaining), 18);

    // Progress came before the terminal message, in order, ending at the "saving" stage.
    const steps = s.msgs.filter(m => m.type === "progress" && m.channel === chDirs).map(m => m.data);
    assert.deepEqual(steps.map(p => p.stage), ["generating", "saving"]);
    assert.ok(steps.every((p, i) => i === 0 || p.percent > steps[i - 1].percent));
    assert.ok(s.msgs.indexOf(doneDirs) > s.msgs.findLastIndex(m => m.type === "progress" && m.channel === chDirs));
    assert.equal(other.msgs.filter(m => m.type === "progress" || m.type === "completed").length, 0);

    // Subscribing after the job finished gives the snapshot and the terminal message at once.
    s.send({ type: "subscribe", channel: chDirs });
    const late = await s.next(m => m.type === "completed" && m.channel === chDirs && m !== doneDirs);
    assert.equal(late.data.result.directions.length, 6);
    assert.equal(late.data.progress.stage, "saving");

    const ends = await Promise.all(poorIds.map(id => p.next(m => m.channel === "job:" + id && (m.type === "completed" || m.type === "failed"))));
    assert.deepEqual(ends.map(m => m.type).sort(), ["completed", "completed", "completed", "failed"]);
    const failed = ends.find(m => m.type === "failed");
    assert.equal(failed.data.error.status, 402, JSON.stringify(failed));
    assert.match(failed.data.error.message, /insufficient credits/);
  } finally {
    for (const s of sockets) s.ws.close();
    await worker?.close();
    await api.close();
    for (const k of ["REDIS_URL", "QUEUE_PREFIX", "QUEUE_WORKER", "QUEUE_WAIT_MS"]) delete process.env[k];
  }
});
