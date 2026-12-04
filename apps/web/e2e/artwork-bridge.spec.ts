// B11: panel artwork SVG <-> Konva bridge in the editor, and the artwork as a
// texture on the 3D fold preview. Konva exposes window.Konva, which the test
// uses to find artwork nodes on the canvas; edits are then checked through the
// inspector, which reads them back from the stored SVG.
import { test, expect, type Page } from "@playwright/test";

interface ArtHit { key: string; cls: string; x: number; y: number; cx: number; cy: number }

// A Circle from the generated artwork whose centre is not covered by text.
async function pickCircle(page: Page): Promise<ArtHit> {
  return page.evaluate(() => {
    const K = (window as unknown as { Konva: { stages: Array<{ find(s: string): unknown[]; getIntersection(p: { x: number; y: number }): unknown; container(): HTMLElement }> } }).Konva;
    const stage = K.stages[0]!;
    const box = stage.container().getBoundingClientRect();
    type N = { getAttr(k: string): string; getClassName(): string; x(): number; y(): number; getClientRect(): { x: number; y: number; width: number; height: number } };
    for (const n of stage.find(".pf-art") as N[]) {
      if (n.getClassName() !== "Circle") continue;
      const r = n.getClientRect();
      const c = { x: r.x + r.width / 2, y: r.y + r.height / 2 };
      if (r.width < 6 || stage.getIntersection(c) !== n) continue;
      return { key: n.getAttr("artKey"), cls: n.getClassName(), x: n.x(), y: n.y(), cx: box.left + c.x, cy: box.top + c.y };
    }
    throw new Error("no uncovered artwork circle on the canvas");
  });
}

async function nodeAttrs(page: Page, key: string): Promise<{ x: number; y: number; fill: string }> {
  return page.evaluate((k) => {
    const K = (window as unknown as { Konva: { stages: Array<{ find(s: string): Array<{ getAttr(a: string): string; x(): number; y(): number; fill(): string }> }> } }).Konva;
    const n = K.stages[0]!.find(".pf-art").find(m => m.getAttr("artKey") === k);
    if (!n) throw new Error("node " + k + " not found");
    return { x: n.x(), y: n.y(), fill: n.fill() };
  }, key);
}

async function openEditor(page: Page): Promise<void> {
  await page.goto("/design/edit");
  await expect(page.getByTestId("art-layers")).not.toHaveText("0", { timeout: 60000 });
  await page.waitForFunction(() => {
    const K = (window as unknown as { Konva?: { stages: Array<{ find(s: string): unknown[] }> } }).Konva;
    return (K?.stages[0]?.find(".pf-art").length ?? 0) > 0;
  }, undefined, { timeout: 60000 });
}

test.describe("artwork bridge", () => {
  test.setTimeout(180000);

  test("dragging an artwork node in Konva is written back to the SVG and undoes", async ({ page }) => {
    await openEditor(page);
    const hit = await pickCircle(page);
    await page.mouse.click(hit.cx, hit.cy);
    await expect(page.getByTestId("selected-id")).toHaveText(hit.key);
    const x0 = Number(await page.getByTestId("art-x").textContent());
    const y0 = Number(await page.getByTestId("art-y").textContent());
    expect(x0).toBeCloseTo(hit.x, 3);
    expect(y0).toBeCloseTo(hit.y, 3);

    await page.mouse.move(hit.cx, hit.cy);
    await page.mouse.down();
    await page.mouse.move(hit.cx + 12, hit.cy + 8, { steps: 6 });
    await page.mouse.up();

    // The inspector re-parses the stored SVG, so these values made the full trip.
    await expect(page.getByTestId("doc-version")).toContainText("v2");
    const x1 = Number(await page.getByTestId("art-x").textContent());
    const y1 = Number(await page.getByTestId("art-y").textContent());
    expect(x1 - x0).toBeCloseTo(12, 0);
    expect(y1 - y0).toBeCloseTo(8, 0);
    // The canvas node rebuilt from the new SVG sits where it was dropped.
    const after = await nodeAttrs(page, hit.key);
    expect(after.x).toBeCloseTo(x1, 3);
    expect(after.y).toBeCloseTo(y1, 3);

    await page.getByRole("button", { name: "Undo" }).click();
    await expect(page.getByTestId("art-x")).toHaveText(String(x0));
  });

  test("changing a fill in the inspector updates the SVG and the Konva node", async ({ page }) => {
    await openEditor(page);
    const hit = await pickCircle(page);
    await page.mouse.click(hit.cx, hit.cy);
    await expect(page.getByTestId("selected-id")).toHaveText(hit.key);
    await page.getByLabel("Fill colour").fill("#123456");
    await expect(page.getByLabel("Fill colour")).toHaveValue("#123456");
    await expect.poll(async () => (await nodeAttrs(page, hit.key)).fill).toBe("#123456");
  });

  test("3D fold preview gets the panel artwork as a texture", async ({ page }) => {
    await openEditor(page);
    await page.getByRole("button", { name: "3D view" }).click();
    const viewer = page.getByTestId("fold-viewer");
    await expect(viewer.locator("canvas").first()).toBeVisible({ timeout: 60000 });
    await expect(viewer).toHaveAttribute("data-artwork-texture", "ready", { timeout: 60000 });
  });
});
