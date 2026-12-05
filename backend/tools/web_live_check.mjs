// A live walk through the web app (apps/web) with NO mocks: every /api call
// goes through the Next rewrite to whichever API is behind API_URL. Each step
// is recorded as PASS or FAIL and the walk goes on, so one break does not hide
// the rest. At the end it lists every API call with its status and any
// browser errors. Written for prompt 11 because the Playwright specs in
// apps/web/e2e mock every API call (see PORTING_NOTES.md, prompt 11).
//
// Needs: the API on API_URL (AUTH_MODE=dev-headers, with the engine bridge),
// the web app running against it without Clerk keys, and the web app's
// dependencies installed (pnpm install), whose Playwright and Chromium it uses:
//   cd apps/web && API_URL=http://127.0.0.1:4000 pnpm dev -p 3100
//   node backend/tools/web_live_check.mjs http://127.0.0.1:3100
// Each run signs in as a new dev user and org (the web app reads its dev
// identity from localStorage), so it starts with 30 FREE credits and no
// projects; the walk spends 17. Exits 1 if any step fails.
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const { chromium } = createRequire(path.join(repo, "apps/web/package.json"))("@playwright/test");

const base = process.argv[2] ?? "http://127.0.0.1:3100";
const results = [];
const api = [];
const problems = [];

const browser = await chromium.launch();
const page = await browser.newPage({ baseURL: base });
// Both ids are new: a user belongs to one org, so an old user in a new org is refused.
const stamp = Date.now();
const identity = { userId: "live-user-" + stamp, orgId: "live-org-" + stamp, role: "Owner" };
await page.addInitScript(id => window.localStorage.setItem("packforge.devIdentity", JSON.stringify(id)), identity);
page.setDefaultTimeout(30000);
page.on("response", r => {
  const u = new URL(r.url());
  if (u.pathname.startsWith("/api/")) api.push(r.request().method() + " " + u.pathname + u.search + " -> " + r.status());
});
page.on("pageerror", e => problems.push("pageerror: " + e.message));
page.on("console", m => { if (m.type() === "error") problems.push("console: " + m.text().slice(0, 300)); });

async function step(name, fn) {
  const before = api.length;
  try {
    const note = await fn();
    results.push({ name, ok: true, note: note ?? "" });
  } catch (e) {
    const alerts = await page.getByRole("alert").allInnerTexts().catch(() => []);
    results.push({ name, ok: false, note: String(e.message).split("\n")[0], alerts: alerts.filter(Boolean) });
  }
  results.at(-1).api = api.slice(before);
}

let designUrl = "";
const project = "Live journey " + Date.now();

await step("projects: create a project", async () => {
  await page.goto("/projects");
  await page.getByLabel("New project name").fill(project);
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("heading", { name: project }).waitFor();
});

await step("projects: add a design with sample copy", async () => {
  const card = page.locator("section.card", { has: page.getByRole("heading", { name: project }) });
  await card.getByRole("button", { name: "Add design" }).click();
  const sample = card.getByLabel("Add sample food label copy");
  if (!(await sample.isChecked())) await sample.check();
  await card.getByRole("button", { name: "Create design" }).click();
  await page.waitForURL(/\/designs\/[^/]+$/);
  designUrl = new URL(page.url()).pathname;
  return designUrl;
});

await step("design hub: run preflight", async () => {
  await page.goto(designUrl);
  await page.getByRole("button", { name: /Run preflight|Run again/ }).click();
  const h = page.getByRole("heading", { name: /^Preflight/ });
  await h.getByText(/Pass|Fail/).waitFor();
  return (await h.innerText()).replace(/\s+/g, " ");
});

await step("compliance: run the check", async () => {
  await page.goto(designUrl + "/compliance");
  await page.getByRole("button", { name: /Run check|Run again/ }).click();
  await page.getByRole("button", { name: "Run again" }).waitFor();
  return (await page.locator("main").innerText()).match(/\d+ blockers? must be fixed|Approve report|approved/i)?.[0] ?? "report shown";
});

await step("compliance: approve the report", async () => {
  const box = page.locator("main input[type=checkbox]").last();
  await box.check();
  await page.getByRole("button", { name: "Approve report" }).click();
  await page.getByText(/Approved/i).first().waitFor();
});

await step("design hub: export SVG", async () => {
  await page.goto(designUrl);
  await page.getByRole("button", { name: "Export files" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("radio", { name: /SVG/ }).click();
  await dialog.getByRole("button", { name: /^Export SVG/ }).click();
  return await dialog.getByRole("status").filter({ hasText: "Downloaded" }).innerText();
});

await step("design hub: post a comment and resolve it", async () => {
  await page.goto(designUrl);
  await page.getByLabel(/Comment on this version/).fill("Logo too small @priya");
  await page.getByRole("button", { name: "Post comment" }).click();
  await page.getByText("Logo too small @priya").waitFor();
  await page.getByRole("button", { name: "Resolve" }).first().click();
  await page.getByText(/resolved/i).first().waitFor();
});

await step("design hub: approve this version", async () => {
  await page.getByRole("button", { name: "Approve this version" }).click();
  await page.getByText(/approved/i).first().waitFor();
});

await step("rfq: find factories", async () => {
  await page.goto(designUrl + "/rfq");
  await page.getByRole("button", { name: "Find factories" }).click();
  await page.waitForTimeout(1500);
  return (await page.locator("main").innerText()).match(/No (verified )?factor[^\n]*|\d+ factor[^\n]*/i)?.[0] ?? "no message";
});

await step("billing page", async () => {
  await page.goto("/billing");
  // The balance is the big number in the first card.
  const balance = page.locator("main p").filter({ hasText: /^\d+$/ }).first();
  await balance.waitFor();
  return "balance " + (await balance.innerText());
});

await step("factories page", async () => {
  await page.goto("/factories");
  await page.waitForLoadState("networkidle");
});

await step("brief -> AI directions (real API)", async () => {
  await page.goto("/brief");
  await page.getByLabel(/product name/i).fill("Ashwagandha Gummies");
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await page.getByRole("button", { name: /generate directions/i }).click();
  await page.waitForURL(/\/brief\/directions/);
  await page.locator("[data-testid=direction-card]").first().waitFor({ timeout: 60000 });
  const n = await page.locator("[data-testid=direction-card]").count();
  const meta = await page.getByTestId("directions-meta").innerText();
  if (n !== 8) throw new Error("expected 8 direction cards, got " + n);
  return n + " cards; " + meta;
});

await step("editor: generate one panel's artwork (real API)", async () => {
  await page.goto("/design/edit");
  await page.waitForFunction(() => (window.Konva?.stages[0]?.find(".pf-art").length ?? 0) > 0, undefined, { timeout: 60000 });
  const panel = page.locator("nav button").first();
  const name = (await panel.textContent()).trim();
  await panel.click();
  await page.getByRole("button", { name: "Generate " + name + " (2 credits)" }).click();
  const st = page.getByTestId("ai-artwork-status");
  await st.filter({ hasText: /Generated|failed|Could not/ }).waitFor({ timeout: 60000 });
  const text = await st.innerText();
  if (!/^Generated 1 of 1 panel/.test(text)) throw new Error(text);
  return text;
});

await step("job socket through the /api/ws rewrite", async () => {
  return await page.evaluate(id => new Promise((resolve, reject) => {
    const ws = new WebSocket((location.protocol === "https:" ? "wss:" : "ws:") + "//" + location.host + "/api/ws");
    const got = [];
    const t = setTimeout(() => reject(new Error("no answer in 10 s; got " + JSON.stringify(got))), 10000);
    ws.onopen = () => ws.send(JSON.stringify({ type: "auth", headers: { "x-user-id": id.userId, "x-org-id": id.orgId, "x-role": id.role } }));
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data); got.push(m);
      if (m.type === "ready") ws.send(JSON.stringify({ type: "subscribe", channel: "job:1" }));
      if (m.type === "error") {
        clearTimeout(t); ws.close();
        if (got.some(x => x.type === "ready")) resolve(JSON.stringify(got)); else reject(new Error("not ready: " + JSON.stringify(got)));
      }
    };
    ws.onerror = () => { clearTimeout(t); reject(new Error("socket error; got " + JSON.stringify(got))); };
  }), identity);
});

await browser.close();
for (const r of results) {
  console.log((r.ok ? "PASS " : "FAIL ") + r.name + (r.note ? "  [" + r.note + "]" : ""));
  if (r.alerts?.length) console.log("     alerts: " + JSON.stringify(r.alerts));
  for (const a of r.api) console.log("     " + a);
}
console.log("\nproblems in the browser (" + problems.length + "):");
for (const p of [...new Set(problems)]) console.log("  " + p);
const failed = results.filter(r => !r.ok).length;
const bad = api.filter(a => / -> (4|5)\d\d$/.test(a));
console.log("\n" + (results.length - failed) + "/" + results.length + " steps passed; " + api.length + " API calls, " + bad.length + " with 4xx/5xx");
process.exitCode = failed ? 1 : 0;
