import { expect, test } from "@playwright/test";

test("home page renders MediCore AI", async ({ page }) => {
  await page.goto("/");
  const heading = page.locator("h1");
  await expect(heading).toContainText("MediCore AI");
  await expect(heading).toBeVisible();
  const fontWeight = await heading.evaluate(
    (el) => getComputedStyle(el).fontWeight,
  );
  expect(Number(fontWeight)).toBeGreaterThanOrEqual(700);
});

test("health endpoint returns ok", async ({ request }) => {
  const response = await request.get("/health");
  expect(response.ok()).toBeTruthy();
  const body = await response.json();
  expect(body.status).toBe("ok");
});
