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
    "0002_staff_departments",
  );
  await expect(page.getByTestId("status-worker")).toContainText("Online");
  await expect(page.getByTestId("status-worker")).toContainText("ARQ");
  await expect(page.getByTestId("status-foundation")).toContainText(
    "8 RBAC Roles",
  );
  await expect(page.getByTestId("status-foundation")).toContainText(
    "hospitals",
  );
  await expect(page.getByTestId("status-foundation")).toContainText(
    "audit_logs",
  );
  await expect(page.getByTestId("status-api-client")).toContainText(
    "React Query + JWT Refresh",
  );
});

test("home page refreshes status through React Query and apiClient", async ({
  page,
}) => {
  let statusRequests = 0;
  page.on("request", (req) => {
    if (req.url().includes("/api/v1/status") && req.method() === "GET") {
      statusRequests += 1;
    }
  });

  await page.goto("/");
  await expect(page.getByTestId("status-backend")).toContainText("Online");
  expect(statusRequests).toBeGreaterThanOrEqual(1);

  const beforeRefresh = statusRequests;
  await page.getByRole("button", { name: "Refresh" }).click();
  await expect(page.getByTestId("status-backend")).toContainText("Online");
  expect(statusRequests).toBeGreaterThan(beforeRefresh);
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
  expect(body.migrations.current_revision).toBe("0002_staff_departments");
  expect(body.cache.status).toBe("ok");
  expect(body.cache.namespaces).toEqual(["session", "cache", "queue"]);
  expect(body.storage.status).toBe("ok");
  expect(body.storage.encryption).toBe("AES256");
  expect(body.worker.status).toBe("ok");
  expect(body.worker.backend).toBe("arq");
  expect(body.worker.max_tries).toBeGreaterThanOrEqual(1);
  expect(body.foundation.logging).toBe("json");
  expect(body.foundation.tenancy).toBe("rls+prefix");
  expect(body.foundation.rbac_roles).toBe(8);
  expect(body.foundation.audit).toBe("append-only");
  expect(body.foundation.registered_models).toEqual(
    expect.arrayContaining([
      "appointments",
      "audit_logs",
      "departments",
      "doctor_schedules",
      "hospitals",
      "staff_attendance",
      "staff_profiles",
      "user_sessions",
      "users",
    ]),
  );
});

test("user can navigate from home page to auth portal and sign in", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByTestId("nav-auth-portal").click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.locator("h1")).toContainText("Authentication & RBAC Portal");

  await page.getByPlaceholder("doctor@medicore.local").fill("doctor@medicore.local");
  await page.locator('input[type="password"]').fill("DoctorPass!123");
  await page.locator("form").getByRole("button", { name: "Sign In" }).click();

  await expect(page.getByTestId("authenticated-role-panel")).toBeVisible();
  await expect(page.getByTestId("current-user-role")).toHaveText("doctor");
});

test("hospital admin can navigate from home page to staff, compliance, and audit log view", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByTestId("nav-auth-portal").click();
  await expect(page).toHaveURL(/\/login$/);

  await page.getByPlaceholder("doctor@medicore.local").fill("admin@medicore.local");
  await page.locator('input[type="password"]').fill("AdminPass!123");
  await page.locator("form").getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByTestId("authenticated-role-panel")).toBeVisible();
  await expect(page.getByTestId("current-user-role")).toHaveText("hospital_admin");

  await page.goto("/");
  await page.getByTestId("nav-admin-staff").click();
  await expect(page).toHaveURL(/\/admin\/staff$/);
  await expect(page.getByTestId("compliance-policy-section")).toBeVisible();
  await expect(page.getByTestId("departments-section")).toBeVisible();
  await expect(page.getByTestId("staff-shifts-section")).toBeVisible();
  await expect(page.getByTestId("doctor-workload-section")).toBeVisible();
  await expect(page.getByTestId("audit-logs-section")).toBeVisible();
});
