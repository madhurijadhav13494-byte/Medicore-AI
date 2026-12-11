"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiClient, ApiError } from "@/lib/api-client";

interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
  role: string;
  hospital_id: string | null;
  permissions: string[];
}

interface SessionItem {
  id: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  is_active: boolean;
}

interface SessionListResponse {
  sessions: SessionItem[];
  total: number;
}

interface TenantItem {
  id: string;
  name: string;
  slug: string;
  status: string;
}

function normalizeSessions(
  payload: SessionListResponse | SessionItem[] | null | undefined,
): SessionItem[] {
  if (Array.isArray(payload)) {
    return payload;
  }
  if (payload && Array.isArray(payload.sessions)) {
    return payload.sessions;
  }
  return [];
}

export default function RoleWorkspacePage() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [tenants, setTenants] = useState<TenantItem[]>([]);
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadWorkspace = useCallback(async () => {
    if (!apiClient.getAccessToken()) {
      setUser(null);
      setSessions([]);
      setTenants([]);
      setError("Please sign in to access your role-gated workspace.");
      return;
    }

    try {
      const profile = await apiClient.get<UserProfile>("/v1/users/me");
      setUser(profile);
      setFullName(profile.full_name);
      setPhone(profile.phone ?? "");
      const [sessionRes, tenantList] = await Promise.all([
        apiClient.get<SessionListResponse | SessionItem[]>("/v1/auth/sessions"),
        apiClient.get<TenantItem[]>("/v1/tenants"),
      ]);
      setSessions(normalizeSessions(sessionRes));
      setTenants(Array.isArray(tenantList) ? tenantList : []);
      setError(null);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Please sign in to access your role-gated workspace.",
      );
    }
  }, []);

  useEffect(() => {
    void loadWorkspace();
  }, [loadWorkspace]);

  async function handleProfileSave(e: React.FormEvent) {
    e.preventDefault();
    setMessage(null);
    setError(null);
    try {
      const updated = await apiClient.patch<UserProfile>("/v1/users/me", {
        full_name: fullName,
        phone: phone || null,
      });
      setUser(updated);
      setMessage("Profile updated.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update profile");
    }
  }

  async function handleRevokeSession(sessionId: string) {
    setMessage(null);
    setError(null);
    try {
      await apiClient.delete(`/v1/auth/sessions/${sessionId}`);
      setMessage("Session revoked.");
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to revoke session");
    }
  }

  return (
    <main className="mx-auto min-h-screen max-w-4xl bg-background p-8 font-sans">
      <div className="mb-6 flex items-center justify-between border-b pb-4">
        <div>
          <h1 className="text-2xl font-bold text-foreground">
            Role-Gated Workspace &amp; Profile
          </h1>
          <p className="text-sm text-muted-foreground">
            Least-privilege permissions, tenant isolation, and active sessions
          </p>
        </div>
        <div className="flex gap-3">
          <Link
            href="/"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Home
          </Link>
          <Link
            href="/login"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Auth Portal
          </Link>
          <Link
            href="/admin/staff"
            data-testid="nav-admin-staff"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            Admin Staff &amp; Audit
          </Link>
        </div>
      </div>

      {message && (
        <div className="mb-4 rounded-md border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-900">
          {message}
        </div>
      )}
      {error && (
        <div className="mb-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          {error}{" "}
          <Link href="/login" className="font-semibold underline">
            Go to Sign In
          </Link>
        </div>
      )}

      {user && (
        <div className="space-y-6">
          <section className="rounded-lg border p-6">
            <h2 className="text-lg font-semibold">Profile Management</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Email: {user.email} | Role: <strong>{user.role}</strong>
            </p>
            <form onSubmit={handleProfileSave} className="mt-4 grid gap-4 sm:grid-cols-2">
              <div>
                <label className="block text-sm font-medium">Full Name</label>
                <input
                  type="text"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="block text-sm font-medium">Phone</label>
                <input
                  type="text"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <div className="sm:col-span-2">
                <button
                  type="submit"
                  className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground"
                >
                  Save Profile
                </button>
              </div>
            </form>
          </section>

          <section data-testid="dashboard-tenants-section" className="rounded-lg border p-6">
            <h2 className="text-lg font-semibold">Accessible Hospital Tenants</h2>
            <ul className="mt-3 space-y-2 text-sm">
              {(Array.isArray(tenants) ? tenants : []).map((t) => (
                <li key={t.id} className="flex items-center justify-between rounded border p-2">
                  <span>
                    <strong>{t.name}</strong> ({t.slug})
                  </span>
                  <span className="rounded bg-muted px-2 py-0.5 text-xs">{t.status}</span>
                </li>
              ))}
            </ul>
          </section>

          <section data-testid="dashboard-sessions-section" className="rounded-lg border p-6">
            <h2 className="text-lg font-semibold">Active &amp; Recent Sessions</h2>
            <ul className="mt-3 space-y-2 text-sm">
              {(Array.isArray(sessions) ? sessions : []).map((s) => (
                <li key={s.id} className="flex items-center justify-between rounded border p-2">
                  <div>
                    <code className="text-xs">{s.id}</code>
                    <div className="text-xs text-muted-foreground">
                      Status: {s.is_active ? "Active" : "Revoked"}
                    </div>
                  </div>
                  {s.is_active && (
                    <button
                      type="button"
                      onClick={() => handleRevokeSession(s.id)}
                      className="rounded border px-2.5 py-1 text-xs font-medium hover:bg-muted"
                    >
                      Revoke
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}
    </main>
  );
}
