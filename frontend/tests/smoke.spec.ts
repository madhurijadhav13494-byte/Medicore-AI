import { expect, test } from "@playwright/test";

test("home page renders MediCore AI and live infrastructure status", async ({
  page,
}) => {
  await page.goto("/");
  const heading = page.locator("h1");
  await expect(heading).toContainText("MediCore AI");
  await expect(heading).toBeVisible();
  const fontWeight = await heading.evaluate(
    (el) => getComputedStyle(el).fontWeight,
  );
  expect(Number(fontWeight)).toBeGreaterThanOrEqual(700);

  await expect(page.getByTestId("status-backend")).toContainText("Online");
  await expect(page.getByTestId("status-database")).toContainText("Connected");
  await expect(page.getByTestId("status-pgvector")).toContainText("Enabled");
  await expect(page.getByTestId("status-cache")).toContainText("Connected");
  await expect(page.getByTestId("status-cache")).toContainText(
    "session, cache, queue",
  );
  await expect(page.getByTestId("status-storage")).toContainText("Connected");
  await expect(page.getByTestId("status-migrations")).toContainText("Applied");
  await expect(page.getByTestId("status-migrations")).toContainText(
    "0001_initial_foundation",
  );
  await expect(page.getByTestId("status-foundation")).toContainText(
    "8 RBAC Roles",
  );
  await expect(page.getByTestId("status-foundation")).toContainText(
    "hospitals",
  );
  await expect(page.getByTestId("status-foundation")).toContainText(
    "audit_logs",
  );
});

test("health endpoint returns ok", async ({ request }) => {
  const response = await request.get("/health");
  expect(response.ok()).toBeTruthy();
  const body = await response.json();
  expect(body.status).toBe("ok");
});

test("backend status endpoint reports healthy database and pgvector", async ({
  request,
}) => {
  const response = await request.get("/api/v1/status");
  expect(response.ok()).toBeTruthy();
  const body = await response.json();
  expect(body.status).toBe("ok");
  expect(body.database.status).toBe("ok");
  expect(body.database.pgvector_enabled).toBe(true);
  expect(body.migrations.status).toBe("ok");
  expect(body.migrations.current_revision).toBe("0001_initial_foundation");
  expect(body.cache.status).toBe("ok");
  expect(body.cache.namespaces).toEqual(["session", "cache", "queue"]);
  expect(body.storage.status).toBe("ok");
  expect(body.storage.encryption).toBe("AES256");
  expect(body.foundation.logging).toBe("json");
  expect(body.foundation.tenancy).toBe("rls+prefix");
  expect(body.foundation.rbac_roles).toBe(8);
  expect(body.foundation.audit).toBe("append-only");
  expect(body.foundation.registered_models).toEqual(
    expect.arrayContaining([
      "audit_logs",
      "hospitals",
      "user_sessions",
      "users",
    ]),
  );
});
