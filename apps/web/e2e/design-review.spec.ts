// Design hub review trail (D70): versions with a compare view, comments and
// approvals, against a stateful mock of the API's design endpoints.
import { test, expect, type Page } from "@playwright/test";

const H1 = "hash-one-aaaa", H2 = "hash-two-bbbb";
const text = (id: string, role: string, t: string, x = 10, y = 20) =>
  ({ id, role, text: t, x, y, fontSizeMm: 3, fontFamily: "Inter", anchor: "start", color: "#000" });
const doc = (hash: string, version: number, H: number, panels: unknown[]) => ({
  id: "d1", projectId: "p1", templateCode: "STE", params: { L: 90, W: 40, H }, materials: { substrate: "SBS", gsm: 350 },
  version, versionHash: hash, ...(version > 1 ? { parentVersionHash: H1 } : {}), panels,
});
const V1 = doc(H1, 1, 150, [{ panelId: "front", graphics: [], finishes: [], texts: [text("t-name", "product-name", "Masala Chai"), text("t-mrp", "mrp", "MRP 120")] }]);
const V2 = doc(H2, 2, 160, [{ panelId: "front", graphics: [], finishes: [], texts: [text("t-name", "product-name", "Masala Chai Gold"), text("t-mrp", "mrp", "MRP 120", 15, 25), text("t-veg", "veg-mark", "Veg")] }]);
const DIFF = {
  materialChanged: false, paramsChanged: ["H"],
  textChanges: [
    { panelId: "front", textId: "t-name", field: "text", from: "Masala Chai", to: "Masala Chai Gold" },
    { panelId: "front", textId: "t-mrp", field: "position", from: [10, 20], to: [15, 25] },
    { panelId: "front", textId: "t-veg", field: "added", from: null, to: "Veg" },
  ],
};

interface Mock { requests: Array<{ method: string; path: string; query: string; body: unknown }> }

async function mockApi(page: Page, role: "Owner" | "Viewer", opts: { versions?: number; approvalStatus?: number } = {}): Promise<Mock> {
  const mock: Mock = { requests: [] };
  const comments: Array<Record<string, unknown>> = [];
  const trail: Array<Record<string, unknown>> = [];
  const versions = [
    { version: 1, versionHash: H1, parentVersionHash: null, createdById: "asha", createdAt: "2026-11-30T10:00:00.000Z" },
    { version: 2, versionHash: H2, parentVersionHash: H1, createdById: "ravi", createdAt: "2026-12-01T11:30:00.000Z" },
  ].slice(0, opts.versions ?? 2);
  const head = versions[versions.length - 1]!.versionHash === H2 ? V2 : V1;
  await page.route(/\/api\//, async r => {
    const url = new URL(r.request().url());
    const path = url.pathname.replace(/^\/api/, "");
    const method = r.request().method();
    const body = r.request().postDataJSON() as Record<string, unknown> | null;
    mock.requests.push({ method, path, query: url.search, body });
    const ok = (json: unknown, status = 200) => r.fulfill({ status, json });
    if (path === "/me") return ok({ userId: "u1", orgId: "o1", role });
    if (path === "/billing") return ok({ credits: 30, plan: { name: "Free", watermarkExports: true }, creditCostPerAction: { export: 5 } });
    if (path === "/designs/d1") return ok({ id: "d1", projectId: "p1", document: head });
    if (path === "/designs/d1/compliance" || path === "/designs/d1/preflight") return ok([]);
    if (path === "/designs/d1/versions") return ok(versions);
    if (path === "/designs/d1/versions/" + H1) return ok(V1);
    if (path === "/designs/d1/versions/" + H2) return ok(V2);
    if (path === "/designs/d1/diff") return ok(DIFF);
    if (path === "/designs/d1/comments" && method === "GET") return ok(comments);
    if (path === "/designs/d1/comments" && method === "POST") {
      const c = { id: "c" + (comments.length + 1), authorId: "u1", mentions: [], status: "open", createdAt: "2026-12-02T09:00:00.000Z", ...body };
      comments.push(c);
      return ok(c, 201);
    }
    const resolve = /^\/comments\/(c\d+)\/resolve$/.exec(path);
    if (resolve) {
      const c = comments.find(x => x.id === resolve[1])!;
      c.status = "resolved";
      return ok(c, 201);
    }
    if (path === "/designs/d1/approvals" && method === "GET") {
      const evs = trail.filter(e => e.designVersionHash === head.versionHash);
      return ok({ trail, headVersionHash: head.versionHash, headDecision: evs.length ? evs[evs.length - 1]!.decision : null });
    }
    if (path === "/designs/d1/approvals" && method === "POST") {
      if (opts.approvalStatus) return ok({ statusCode: opts.approvalStatus, message: "Viewers cannot approve designs" }, opts.approvalStatus);
      const ev = { ...body, actorId: "u1", actorRole: role, atIso: "2026-12-02T09:05:00.000Z" };
      trail.push(ev);
      return ok({ seq: trail.length, ...ev }, 201);
    }
    return ok({ message: "unmocked " + method + " " + path }, 404);
  });
  return mock;
}

test("versions list the history and compare the previous version with the current one", async ({ page }) => {
  const mock = await mockApi(page, "Owner");
  await page.goto("/designs/d1");
  const versions = page.getByTestId("versions");
  await expect(versions.getByTestId("version-row")).toHaveCount(2);
  await expect(versions.getByTestId("version-row").first()).toContainText("v2");
  await expect(versions.getByTestId("version-row").first()).toContainText("Current");
  await expect(versions.getByTestId("version-row").first()).toContainText("ravi");

  await expect(page.getByTestId("diff-summary")).toHaveText("4 changes. Artwork is not compared.");
  const diff = page.getByTestId("diff");
  await expect(diff.getByRole("row", { name: /^H 150 mm 160 mm$/ })).toBeVisible();
  const rows = diff.getByTestId("diff-row");
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0)).toHaveText(/Front.*product-name.*Text changed.*Masala Chai.*Masala Chai Gold/);
  await expect(rows.nth(1)).toHaveText(/mrp.*Moved.*10, 20 mm.*15, 25 mm/);
  await expect(rows.nth(2)).toHaveText(/veg-mark.*Added.*Veg/);
  const call = mock.requests.find(r => r.path === "/designs/d1/diff")!;
  expect(new URLSearchParams(call.query).get("from")).toBe(H1);
  expect(new URLSearchParams(call.query).get("to")).toBe(H2);

  await page.getByLabel("Compare from").selectOption(H2);
  await expect(page.getByTestId("compare")).toContainText("Pick two different versions.");
  await expect(page.getByTestId("diff")).toHaveCount(0);
});

test("a design with one version explains there is nothing to compare", async ({ page }) => {
  await mockApi(page, "Owner", { versions: 1 });
  await page.goto("/designs/d1");
  await expect(page.getByTestId("versions")).toContainText("This design has one version.");
  await expect(page.getByTestId("compare")).toHaveCount(0);
});

test("comments are pinned to a panel of the current version, show mentions, and resolve", async ({ page }) => {
  const mock = await mockApi(page, "Owner");
  await page.goto("/designs/d1");
  const box = page.getByTestId("comments");
  await expect(box).toContainText("No comments yet.");
  const panel = box.getByLabel("Panel");
  const panelName = (await panel.locator("option").nth(1).textContent())!;
  await panel.selectOption({ index: 1 });
  await box.getByLabel(/Comment on this version/).fill("Bigger logo please @ravi");
  await box.getByRole("button", { name: "Post comment" }).click();

  const item = box.getByTestId("comment");
  await expect(item).toHaveCount(1);
  await expect(item).toContainText("u1 on " + panelName + ", v2");
  await expect(item.locator("strong", { hasText: "@ravi" })).toBeVisible();
  const post = mock.requests.find(r => r.method === "POST" && r.path === "/designs/d1/comments")!;
  expect(post.body).toMatchObject({ designVersionHash: H2, body: "Bigger logo please @ravi", anchor: { kind: "panel2d" } });
  const anchor = (post.body as { anchor: { panelId: string; x: number; y: number } }).anchor;
  expect(anchor.panelId).toBeTruthy();
  expect(anchor.x).toBeGreaterThan(0);
  await expect(page.getByTestId("version-row").first().locator("td").last()).toHaveText("1");

  await item.getByRole("button", { name: "Resolve" }).click();
  await expect(box.getByTestId("comment")).toHaveCount(0);
  await expect(box).toContainText("No open comments.");
  await box.getByLabel("Show 1 resolved").check();
  await expect(box.getByTestId("comment")).toContainText("Resolved");
  await expect(page.getByTestId("version-row").first().locator("td").last()).toHaveText("0");
});

test("approving records the decision for the current version", async ({ page }) => {
  const mock = await mockApi(page, "Owner");
  await page.goto("/designs/d1");
  const box = page.getByTestId("approvals");
  await expect(box.getByTestId("head-decision")).toHaveText("No decision");
  await box.getByLabel("Note (optional)").fill("Ready for print");
  await box.getByRole("button", { name: "Approve this version" }).click();
  await expect(box.getByTestId("head-decision")).toHaveText("Approved");
  await expect(box.getByTestId("approval-row")).toContainText("Ready for print");
  await expect(box.getByTestId("approval-row")).toContainText("u1 (Owner)");
  await expect(page.getByTestId("version-row").first()).toContainText("Approved");
  expect(mock.requests.find(r => r.method === "POST" && r.path === "/designs/d1/approvals")!.body)
    .toEqual({ designVersionHash: H2, decision: "approved", note: "Ready for print" });

  await box.getByRole("button", { name: "Request changes" }).click();
  await expect(box.getByTestId("head-decision")).toHaveText("Changes requested");
  await expect(box.getByTestId("approval-row")).toHaveCount(2);
});

test("viewers can comment but see no approve or resolve controls", async ({ page }) => {
  await mockApi(page, "Viewer");
  await page.goto("/designs/d1");
  const approvals = page.getByTestId("approvals");
  await expect(approvals).toContainText("Viewers can comment but cannot approve.");
  await expect(approvals.getByRole("button")).toHaveCount(0);
  const box = page.getByTestId("comments");
  await box.getByLabel(/Comment on this version/).fill("Looks good");
  await box.getByRole("button", { name: "Post comment" }).click();
  await expect(box.getByTestId("comment")).toHaveCount(1);
  await expect(box.getByRole("button", { name: "Resolve" })).toHaveCount(0);
});

test("an approval the API refuses is reported", async ({ page }) => {
  await mockApi(page, "Owner", { approvalStatus: 403 });
  await page.goto("/designs/d1");
  const box = page.getByTestId("approvals");
  await box.getByRole("button", { name: "Approve this version" }).click();
  await expect(box.getByRole("alert")).toHaveText("Viewers cannot approve designs");
  await expect(box.getByTestId("head-decision")).toHaveText("No decision");
});
