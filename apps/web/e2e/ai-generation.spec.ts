// AI generation through the job queue (D69): the directions gallery and the
// editor's panel artwork post with async: true, follow queued jobs on the
// job:{id} socket channel (mocked with routeWebSocket), fall back to polling,
// and report credits and failures.
import { test, expect, type Page } from "@playwright/test";
import { accepted, body, directionsResult, mockDirectionsInline, mockJobSocket } from "./fixtures";

const status = (page: Page) => page.getByTestId("directions-status");
const cards = (page: Page) => page.locator("[data-testid=direction-card]");

test.describe("directions gallery", () => {
  test("queued directions follow the job socket, are cached, and hand the pick to the editor", async ({ page }) => {
    const sock = await mockJobSocket(page);
    const posts: Array<Record<string, unknown>> = [];
    await page.route("**/api/ai/directions", r => { posts.push(body(r.request())); return r.fulfill(accepted("g1")); });

    await page.goto("/brief/directions?name=Tea&category=beverage&minimalism=70");
    const ws = await sock.waitForSubscribe("job:g1");
    sock.send(ws, { type: "snapshot", channel: "job:g1", data: { id: "g1", name: "directions", state: "waiting" } });
    await expect(status(page)).toHaveText("Queued");
    sock.send(ws, { type: "progress", channel: "job:g1", data: { stage: "generating", percent: 10 } });
    await expect(status(page)).toHaveText("Generating (10%)");
    await expect(cards(page)).toHaveCount(0);
    sock.send(ws, { type: "completed", channel: "job:g1", data: { id: "g1", name: "directions", state: "completed", result: directionsResult(20) } });
    await expect(cards(page)).toHaveCount(8);
    await expect(page.getByTestId("directions-meta")).toHaveText("mock provider. 20 credits left.");
    expect(posts).toEqual([expect.objectContaining({ productName: "Tea", category: "beverage", minimalism: 70, count: 8, baseSeed: 1000, async: true })]);

    // A reload shows the cached set and spends nothing.
    await page.reload();
    await expect(cards(page)).toHaveCount(8);
    expect(posts).toHaveLength(1);

    await cards(page).nth(3).getByRole("button", { name: "Open in editor" }).click();
    await page.waitForURL(/\/design\/edit$/);
    await expect(page.getByTestId("ai-artwork")).toContainText("Direction: Direction 3", { timeout: 60000 });
  });

  test("falls back to polling the job when the socket is unavailable", async ({ page }) => {
    await page.routeWebSocket("**/api/ws", ws => ws.close());
    await page.route("**/api/ai/directions", r => r.fulfill(accepted("g2")));
    let polls = 0;
    await page.route("**/api/jobs/g2", r => {
      polls++;
      return r.fulfill({ json: polls < 2
        ? { id: "g2", name: "directions", state: "active", progress: { stage: "generating", percent: 10 } }
        : { id: "g2", name: "directions", state: "completed", result: directionsResult(10) } });
    });
    await page.goto("/brief/directions?name=Tea");
    await expect(cards(page)).toHaveCount(8, { timeout: 15000 });
    await expect(page.getByTestId("directions-meta")).toHaveText("mock provider. 10 credits left.");
    expect(polls).toBeGreaterThanOrEqual(2);
  });

  test("a failed job and an unpaid request are reported", async ({ page }) => {
    const sock = await mockJobSocket(page);
    let n = 0;
    await page.route("**/api/ai/directions", r => {
      n++;
      return n === 1 ? r.fulfill(accepted("g3"))
        : r.fulfill({ status: 402, json: { statusCode: 402, message: "insufficient credits: have 4, need 10 for generation" } });
    });
    await page.goto("/brief/directions?name=Tea");
    const ws = await sock.waitForSubscribe("job:g3");
    sock.send(ws, { type: "failed", channel: "job:g3", data: { id: "g3", name: "directions", state: "failed", error: { status: 502, message: "direction provider remote failed: timeout" } } });
    const alert = page.getByRole("main").getByRole("alert"); // Next's route announcer is also an alert
    await expect(alert).toContainText("Could not generate directions: direction provider remote failed: timeout");

    await alert.getByRole("button", { name: "Try again" }).click();
    await expect(alert).toContainText("insufficient credits: have 4, need 10 for generation");
    await expect(alert.getByRole("link", { name: "Buy credits or change plan" })).toHaveAttribute("href", "/billing");
    expect(n).toBe(2);
  });

  test("regenerate sends the slider value with a new seed", async ({ page }) => {
    const posts = await mockDirectionsInline(page);
    await page.goto("/brief/directions?name=Tea&minimalism=20");
    await expect(cards(page)).toHaveCount(8);
    await page.getByLabel("Minimalism").fill("80");
    await page.getByRole("button", { name: "Regenerate (10 credits)" }).click();
    await page.waitForURL(/seed=1007/);
    await expect.poll(() => posts.length).toBe(2);
    expect(posts[1]).toMatchObject({ minimalism: 80, baseSeed: 1007 });
  });
});

const artSvg = (b: Record<string, unknown>) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${b.widthMm} ${b.heightMm}"><rect x="0" y="0" width="${b.widthMm}" height="${b.heightMm}" fill="#123456"/></svg>`;

// Artwork nodes on the Konva canvas filled with the test colour.
const generatedNodes = (page: Page) => page.evaluate(() => {
  const K = (window as unknown as { Konva: { stages: Array<{ find(s: string): Array<{ getAttr(a: string): unknown }> }> } }).Konva;
  return K.stages[0]!.find(".pf-art").filter(n => String(n.getAttr("fill")).toLowerCase() === "#123456").length;
});

async function openEditor(page: Page): Promise<void> {
  await page.goto("/design/edit");
  await expect(page.getByTestId("art-layers")).not.toHaveText("0", { timeout: 60000 });
  await page.waitForFunction(() => {
    const K = (window as unknown as { Konva?: { stages: Array<{ find(s: string): unknown[] }> } }).Konva;
    return (K?.stages[0]?.find(".pf-art").length ?? 0) > 0;
  }, undefined, { timeout: 60000 });
}

test.describe("editor artwork", () => {
  test.setTimeout(180000);

  test("one panel is generated as a queued job, shown with progress, and undoes", async ({ page }) => {
    const sock = await mockJobSocket(page);
    let req: Record<string, unknown> = {};
    await page.route("**/api/ai/artwork", r => { req = body(r.request()); return r.fulfill(accepted("a1")); });
    await openEditor(page);
    const panel = page.locator("nav button").first();
    const name = (await panel.textContent())!.trim();
    await panel.click();
    await page.getByRole("button", { name: "Generate " + name + " (2 credits)" }).click();

    const ws = await sock.waitForSubscribe("job:a1");
    const st = page.getByTestId("ai-artwork-status");
    sock.send(ws, { type: "progress", channel: "job:a1", data: { stage: "generating", percent: 10 } });
    await expect(st).toHaveText("Generating (10%)");
    expect(req).toMatchObject({ direction: { id: "dir-demo" }, productName: "Ashwagandha Gummies", async: true });
    sock.send(ws, { type: "completed", channel: "job:a1", data: { id: "a1", name: "render", state: "completed",
      result: { provider: "mock", panelId: req.panelId, svg: artSvg(req), creditsRemaining: 28 } } });
    await expect(st).toHaveText("Generated 1 of 1 panel with the mock provider. 28 credits left.");
    await expect.poll(() => generatedNodes(page)).toBe(1);

    await page.getByRole("button", { name: "Undo" }).click();
    await expect.poll(() => generatedNodes(page)).toBe(0);
    await expect(page.getByRole("button", { name: "Undo" })).toBeDisabled();
  });

  test("all panels run as separate jobs; failures are counted and the rest apply as one undo step", async ({ page }) => {
    let n = 0;
    const panelIds: string[] = [];
    await page.route("**/api/ai/artwork", r => {
      const b = body(r.request());
      panelIds.push(String(b.panelId));
      n++;
      if (n === 2) return r.fulfill({ status: 402, json: { statusCode: 402, message: "insufficient credits: have 0, need 2 for render" } });
      return r.fulfill({ json: { provider: "mock", panelId: b.panelId, svg: artSvg(b), creditsRemaining: 100 - 2 * n } });
    });
    await openEditor(page);
    const total = await page.locator("nav button").count();
    await page.getByRole("button", { name: `Generate all ${total} panels (${total * 2} credits)` }).click();

    const st = page.getByTestId("ai-artwork-status");
    await expect(st).toHaveText(new RegExp(`^Generated ${total - 1} of ${total} panels with the mock provider\\. 1 failed: insufficient credits: have 0, need 2 for render\\. \\d+ credits left\\.$`));
    await expect(st).toHaveAttribute("role", "alert");
    expect(new Set(panelIds).size).toBe(total);
    await expect.poll(() => generatedNodes(page)).toBe(total - 1);

    await page.getByRole("button", { name: "Undo" }).click();
    await expect.poll(() => generatedNodes(page)).toBe(0);
    await expect(page.getByRole("button", { name: "Undo" })).toBeDisabled();
  });
});
