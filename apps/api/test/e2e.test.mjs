// End-to-end tests against a real Postgres. They use their own schema
// (api_test), which is dropped and re-migrated on every run.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import path from "node:path";
import http from "node:http";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const base = process.env.TEST_DATABASE_URL ?? "postgresql://packforge:packforge@localhost:5432/packforge";
process.env.DATABASE_URL = base + "?schema=api_test";
process.env.AUTH_MODE = "dev-headers";
process.env.ADMIN_USER_IDS = "admin1";
delete process.env.REGISTRY_LOOKUP;
delete process.env.NODE_ENV;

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
