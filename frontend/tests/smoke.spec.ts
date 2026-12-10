import { expect, test } from "@playwright/test";

test("home page renders MediCore AI", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("h1")).toContainText("MediCore AI");
});

test("health endpoint returns ok", async ({ request }) => {
  const response = await request.get("/health");
  expect(response.ok()).toBeTruthy();
  const body = await response.json();
  expect(body.status).toBe("ok");
});
