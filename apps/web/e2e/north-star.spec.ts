// North-star journey E2E (spec section 8). Route-mocked; PF_E2E_LIVE=1 for full-stack.
import { test, expect } from "@playwright/test";
import { mockDirectionsInline } from "./fixtures";
// Directions come from POST /ai/directions (D69); these tests answer it inline. ai-generation.spec.ts covers the queued path.
test("landing loads with brand", async ({ page }) => { await page.goto("/"); await expect(page.locator("body")).toContainText(/packforge/i); });
test("brief wizard navigates to directions", async ({ page }) => {
  const bodies = await mockDirectionsInline(page);
  await page.goto("/brief");
  await page.getByLabel(/product name/i).fill("Ashwagandha Gummies");
  await page.getByRole("button", { name: "Next", exact: true }).click(); // Product -> Commercial
  await page.getByRole("button", { name: "Next", exact: true }).click(); // Commercial -> Style
  await page.getByRole("button", { name: /generate directions/i }).click();
  await page.waitForURL(/\/brief\/directions\?name=Ashwagandha/, { timeout: 15000 });
  await expect(page.getByRole("heading", { name: /Ashwagandha Gummies/ })).toBeVisible();
  await expect(page.locator("[data-testid=direction-card]")).toHaveCount(8);
  expect(bodies).toEqual([expect.objectContaining({ productName: "Ashwagandha Gummies", category: "food", minimalism: 35, count: 8, async: true })]);
});
test("directions gallery renders 8 cards", async ({ page }) => {
  await mockDirectionsInline(page);
  await page.goto("/brief/directions");
  await expect(page.locator("[data-testid=direction-card]").first()).toBeVisible({ timeout: 15000 });
  await expect(page.locator("[data-testid=direction-card]")).toHaveCount(8);
});
test("compliance gate blocks approval while blockers exist", async ({ page }) => {
  const hash = "v-blocked";
  await page.route("**/api/me", r => r.fulfill({ json: { role: "Owner" } }));
  await page.route("**/api/designs/d-blocked", r => r.fulfill({ json: { id: "d-blocked", projectId: "p1", document: { versionHash: hash } } }));
  await page.route("**/api/designs/d-blocked/compliance", r => r.fulfill({ json: [{
    id: "c-blocked", designVersionHash: hash, rulesetVersion: "IN-1", createdAt: "2026-12-01T00:00:00Z", approvedAt: null, approvedByUserId: null,
    report: { jurisdiction: "IN", category: "food", findings: [{ rule: "LM_MRP_MISSING", severity: "BLOCKER", message: "MRP block missing" }], drafted: [] },
  }] }));
  await page.goto("/designs/d-blocked/compliance");
  await expect(page.getByText("LM_MRP_MISSING")).toBeVisible({ timeout: 15000 });
  await expect(page.getByText(/1 blocker must be fixed/)).toBeVisible();
  await expect(page.getByRole("button", { name: /approve report/i })).toHaveCount(0);
});
test("3D fold viewer mounts canvas", async ({ page }) => { await page.goto("/design/demo"); await expect(page.locator("canvas").first()).toBeVisible({ timeout: 20000 }); });
