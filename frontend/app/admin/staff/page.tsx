"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiClient, ApiError } from "@/lib/api-client";
import { ensureArray } from "@/lib/utils";

interface CompliancePolicy {
  hospital_id: string;
  hospital_name: string;
  consent_policy_version: string;
  data_retention_days: number;
  encryption_in_transit: string;
  encryption_at_rest: string;
}

interface DepartmentSummary {
  name: string;
  head_count: number;
  on_duty_count: number;
  utilization_pct: number;
}

interface StaffShiftItem {
  user_id: string;
  full_name: string;
  email: string;
  role: string;
  department: string;
  shift_window: string;
  attendance_status: string;
}

interface DoctorWorkloadItem {
  user_id: string;
  doctor_name: string;
  department: string;
  assigned_patients: number;
  completed_encounters: number;
  capacity_pct: number;
}

interface AdminStaffOverview {
  hospital_id: string;
  hospital_name: string;
  compliance: CompliancePolicy;
  departments: DepartmentSummary[];
  staff_shifts: StaffShiftItem[];
  doctor_workload: DoctorWorkloadItem[];
}

interface AuditLogEntry {
  id: string;
  hospital_id: string | null;
  actor_user_id: string | null;
  actor_role: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  outcome: string;
  details: Record<string, unknown> | null;
  occurred_at: string;
}

interface AuditLogListResponse {
  items: AuditLogEntry[];
  total: number;
}

interface DoctorWorkloadStats {
  doctor_id: string;
  doctor_name: string;
  specialization: string | null;
  department_name: string | null;
  total_appointments: number;
  scheduled_appointments: number;
  completed_appointments: number;
  cancelled_appointments: number;
  scheduled_hours: number;
  utilization_pct: number;
  is_available: boolean;
}

interface HospitalWorkloadResponse {
  hospital_id: string;
  total_doctors: number;
  total_staff: number;
  total_appointments: number;
  doctors: DoctorWorkloadStats[];
}

export default function HospitalAdminStaffPage() {
  const [overview, setOverview] = useState<AdminStaffOverview | null>(null);
  const [workload, setWorkload] = useState<HospitalWorkloadResponse | null>(null);
  const [auditLogs, setAuditLogs] = useState<AuditLogEntry[]>([]);
  const [consentVersion, setConsentVersion] = useState("1.0");
  const [retentionDays, setRetentionDays] = useState(2555);
  const [deptName, setDeptName] = useState("");
  const [deptCode, setDeptCode] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    if (!apiClient.getAccessToken()) {
      setOverview(null);
      setWorkload(null);
      setAuditLogs([]);
      setError(
        "Sign in as a Hospital Admin (admin@medicore.local) to manage staff and view audit logs.",
      );
      setLoading(false);
      return;
    }
    try {
      const [overviewRes, auditRes, workloadRes] = await Promise.all([
        apiClient.get<AdminStaffOverview>("/v1/admin/staff/overview"),
        apiClient.get<AuditLogListResponse>("/v1/audit-logs?limit=50"),
        apiClient.get<HospitalWorkloadResponse>("/v1/staff/workload").catch(() => null),
      ]);
      setOverview(overviewRes);
      setWorkload(workloadRes);
      setConsentVersion(overviewRes.compliance.consent_policy_version);
      setRetentionDays(overviewRes.compliance.data_retention_days);
      setAuditLogs(ensureArray(auditRes?.items));
    } catch (err) {
      setOverview(null);
      setError(
        err instanceof ApiError && err.status !== 401
          ? err.message
          : "Sign in as a Hospital Admin (admin@medicore.local) to manage staff and view audit logs.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  async function handleComplianceSave(e: React.FormEvent) {
    e.preventDefault();
    setMessage(null);
    setError(null);
    try {
      const updated = await apiClient.patch<CompliancePolicy>("/v1/tenants/compliance", {
        consent_policy_version: consentVersion,
        data_retention_days: Number(retentionDays),
      });
      setOverview((prev) => (prev ? { ...prev, compliance: updated } : prev));
      setMessage("Consent & data retention policy updated and recorded in audit trail.");
      const auditRes = await apiClient.get<AuditLogListResponse>("/v1/audit-logs?limit=50");
      setAuditLogs(ensureArray(auditRes?.items));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update compliance policy");
    }
  }

  async function handleCreateDepartment(e: React.FormEvent) {
    e.preventDefault();
    setMessage(null);
    setError(null);
    try {
      await apiClient.post("/v1/departments", {
        name: deptName,
        code: deptCode,
      });
      setDeptName("");
      setDeptCode("");
      setMessage("Department created and persisted to hospital directory.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create department");
    }
  }

  return (
    <main className="mx-auto min-h-screen max-w-6xl bg-background p-8 font-sans">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4 border-b pb-4">
        <div>
          <h1 className="text-2xl font-bold text-foreground">
            Hospital Admin: Staff, Workload &amp; Compliance
          </h1>
          <p className="text-sm text-muted-foreground">
            Department staffing, shift attendance, doctor workload, retention controls, and immutable audit trail
          </p>
        </div>
        <nav className="flex flex-wrap gap-3" aria-label="Admin Navigation">
          <Link
            href="/"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Home
          </Link>
          <Link
            href="/dashboard"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Role Workspace
          </Link>
          <Link
            href="/login"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Auth Portal
          </Link>
        </nav>
      </div>

      {message && (
        <div
          data-testid="admin-success-banner"
          className="mb-4 rounded-md border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-900"
        >
          {message}
        </div>
      )}

      {error && (
        <div
          data-testid="admin-error-banner"
          className="mb-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900"
        >
          {error}{" "}
          <Link href="/login" className="font-semibold underline">
            Go to Sign In
          </Link>
        </div>
      )}

      {loading && !overview && (
        <p className="text-sm text-muted-foreground">Loading hospital admin telemetry...</p>
      )}

      {overview && (
        <div className="space-y-8">
          <section
            data-testid="compliance-policy-section"
            className="rounded-lg border p-6"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-lg font-semibold">
                  Consent &amp; Data Retention Policy — {overview.hospital_name}
                </h2>
                <p className="text-sm text-muted-foreground">
                  In-Transit: <strong>{overview.compliance.encryption_in_transit}</strong> | At-Rest:{" "}
                  <strong>{overview.compliance.encryption_at_rest}</strong>
                </p>
              </div>
              <button
                type="button"
                onClick={() => void loadData()}
                className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
              >
                Refresh All
              </button>
            </div>
            <form
              onSubmit={handleComplianceSave}
              className="mt-4 grid gap-4 sm:grid-cols-3 sm:items-end"
            >
              <div>
                <label className="block text-sm font-medium" htmlFor="consent-version">
                  Consent Policy Version
                </label>
                <input
                  id="consent-version"
                  type="text"
                  required
                  value={consentVersion}
                  onChange={(e) => setConsentVersion(e.target.value)}
                  className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-sm font-medium" htmlFor="retention-days">
                  Data Retention (Days)
                </label>
                <input
                  id="retention-days"
                  type="number"
                  min={30}
                  max={36500}
                  required
                  value={retentionDays}
                  onChange={(e) => setRetentionDays(Number(e.target.value))}
                  className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <button
                type="submit"
                className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
              >
                Save Compliance Policy
              </button>
            </form>
          </section>

          <section data-testid="departments-section" className="rounded-lg border p-6">
            <h2 className="text-lg font-semibold">Departments</h2>
            <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {ensureArray(overview.departments).map((dept) => (
                <div key={dept.name} className="rounded-md border p-4">
                  <div className="font-medium">{dept.name}</div>
                  <div className="mt-1 text-sm text-muted-foreground">
                    Staff: {dept.on_duty_count}/{dept.head_count} on duty | Utilization:{" "}
                    {dept.utilization_pct}%
                  </div>
                </div>
              ))}
            </div>
            <form
              onSubmit={handleCreateDepartment}
              className="mt-4 grid gap-3 border-t pt-4 sm:grid-cols-3 sm:items-end"
            >
              <div>
                <label className="block text-sm font-medium" htmlFor="dept-name">
                  New Department Name
                </label>
                <input
                  id="dept-name"
                  type="text"
                  required
                  value={deptName}
                  onChange={(e) => setDeptName(e.target.value)}
                  placeholder="Cardiology"
                  className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-sm font-medium" htmlFor="dept-code">
                  Department Code
                </label>
                <input
                  id="dept-code"
                  type="text"
                  required
                  value={deptCode}
                  onChange={(e) => setDeptCode(e.target.value)}
                  placeholder="CARDIO"
                  className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <button
                type="submit"
                className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
              >
                Add Department
              </button>
            </form>
          </section>

          <section data-testid="staff-shifts-section" className="rounded-lg border p-6">
            <h2 className="text-lg font-semibold">Staff Shift &amp; Attendance</h2>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b text-muted-foreground">
                  <tr>
                    <th className="py-2 pr-4">Staff Member</th>
                    <th className="py-2 pr-4">Role</th>
                    <th className="py-2 pr-4">Department</th>
                    <th className="py-2 pr-4">Shift Window</th>
                    <th className="py-2">Attendance</th>
                  </tr>
                </thead>
                <tbody>
                  {ensureArray(overview.staff_shifts).map((staff) => (
                    <tr key={staff.user_id} className="border-b last:border-b-0">
                      <td className="py-2 pr-4 font-medium">{staff.full_name}</td>
                      <td className="py-2 pr-4">{staff.role}</td>
                      <td className="py-2 pr-4">{staff.department}</td>
                      <td className="py-2 pr-4">{staff.shift_window}</td>
                      <td className="py-2">
                        <span className="rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-900">
                          {staff.attendance_status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section data-testid="doctor-workload-section" className="rounded-lg border p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-lg font-semibold">
                Doctor Workload &amp; Appointment Statistics
              </h2>
              {workload && (
                <span className="text-xs text-muted-foreground">
                  Doctors: {workload.total_doctors} | Staff: {workload.total_staff} | Appointments:{" "}
                  {workload.total_appointments}
                </span>
              )}
            </div>
            <div className="mt-4 grid gap-4 sm:grid-cols-2">
              {workload && ensureArray(workload.doctors).length > 0
                ? ensureArray(workload.doctors).map((doc) => (
                    <div key={doc.doctor_id} className="rounded-md border p-4">
                      <div className="font-medium">{doc.doctor_name}</div>
                      <div className="text-xs text-muted-foreground">
                        {doc.department_name ?? "Unassigned"}
                        {doc.specialization ? ` — ${doc.specialization}` : ""}
                      </div>
                      <div className="mt-2 text-sm">
                        Appointments: <strong>{doc.total_appointments}</strong> (Scheduled:{" "}
                        <strong>{doc.scheduled_appointments}</strong>, Completed:{" "}
                        <strong>{doc.completed_appointments}</strong>) | Utilization:{" "}
                        <strong>{doc.utilization_pct}%</strong>
                      </div>
                    </div>
                  ))
                : ensureArray(overview.doctor_workload).map((doc) => (
                    <div key={doc.user_id} className="rounded-md border p-4">
                      <div className="font-medium">{doc.doctor_name}</div>
                      <div className="text-xs text-muted-foreground">{doc.department}</div>
                      <div className="mt-2 text-sm">
                        Assigned Patients: <strong>{doc.assigned_patients}</strong> | Completed
                        Encounters: <strong>{doc.completed_encounters}</strong> | Capacity:{" "}
                        <strong>{doc.capacity_pct}%</strong>
                      </div>
                    </div>
                  ))}
            </div>
          </section>

          <section data-testid="audit-logs-section" className="rounded-lg border p-6">
            <h2 className="text-lg font-semibold">Immutable Audit Trail</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Append-only compliance events scoped to {overview.hospital_name}
            </p>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b text-muted-foreground">
                  <tr>
                    <th className="py-2 pr-4">Occurred At</th>
                    <th className="py-2 pr-4">Action</th>
                    <th className="py-2 pr-4">Resource</th>
                    <th className="py-2 pr-4">Actor Role</th>
                    <th className="py-2">Outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {ensureArray(auditLogs).map((log) => (
                    <tr key={log.id} className="border-b last:border-b-0">
                      <td className="py-2 pr-4 font-mono text-xs">
                        {new Date(log.occurred_at).toLocaleString()}
                      </td>
                      <td className="py-2 pr-4 font-medium">{log.action}</td>
                      <td className="py-2 pr-4">{log.resource_type}</td>
                      <td className="py-2 pr-4">{log.actor_role ?? "system"}</td>
                      <td className="py-2">{log.outcome}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </main>
  );
}
