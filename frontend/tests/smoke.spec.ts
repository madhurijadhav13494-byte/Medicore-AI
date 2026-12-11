import { expect, test } from "@playwright/test";

test("home page renders MediCore Health and live infrastructure status", async ({
  page,
}) => {
  await page.goto("/");
  const heading = page.locator("h1");
  await expect(heading).toContainText("MediCore Health");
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
    "0003_patients_appointments_emr",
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
  expect(body.migrations.current_revision).toBe("0003_patients_appointments_emr");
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
      "medical_documents",
      "medical_record_versions",
      "medical_records",
      "patients",
      "prescriptions",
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

  const pageErrors: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));

  await page.goto("/");
  await page.getByTestId("nav-role-workspace").click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByTestId("dashboard-tenants-section")).toBeVisible();
  await expect(page.getByTestId("dashboard-sessions-section")).toBeVisible();
  expect(pageErrors).toEqual([]);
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

test("user can navigate from home page to patients and appointments-emr workspaces", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByTestId("nav-patients").click();
  await expect(page).toHaveURL(/\/patients$/);
  await expect(page.getByTestId("patient-registration-section")).toBeVisible();
  await expect(page.getByTestId("patient-directory-section")).toBeVisible();

  await page.goto("/");
  await page.getByTestId("nav-clinical-appointments").click();
  await expect(page).toHaveURL(/\/clinical\/appointments-emr$/);
  await expect(page.getByTestId("appointment-booking-section")).toBeVisible();
  await expect(page.getByTestId("appointment-calendar-section")).toBeVisible();
  await expect(page.getByTestId("dispatch-reminders-btn")).toBeVisible();
  await expect(page.getByLabel("Recurring Series")).toBeVisible();
  await expect(page.getByLabel("Emergency Override")).toBeVisible();
  await expect(page.getByTestId("emr-workspace-section")).toBeVisible();
});

test("unauthenticated admin staff visit avoids 401 calls and user can register without validation error", async ({
  page,
}) => {
  const unauthorizedUrls: string[] = [];
  page.on("response", (response) => {
    if (response.status() === 401) {
      unauthorizedUrls.push(response.url());
    }
  });

  await page.goto("/admin/staff");
  await expect(page.getByTestId("admin-error-banner")).toBeVisible();
  await expect(page.getByTestId("admin-error-banner")).toContainText("Sign in");
  expect(unauthorizedUrls).toEqual([]);

  await page.goto("/login");
  await page.getByRole("button", { name: "Register" }).click();
  const uniqueEmail = `smoke.reg.${Date.now()}@medicore.local`;
  await page.getByPlaceholder("Jane Doe").fill("Smoke Test User");
  await page.getByPlaceholder("jane@medicore.local").fill(uniqueEmail);
  await page.locator('input[type="password"]').fill("SmokePass!123");
  await page.getByRole("button", { name: "Create Account" }).click();

  await expect(page.locator("h2")).toContainText("Verify Account");
});
