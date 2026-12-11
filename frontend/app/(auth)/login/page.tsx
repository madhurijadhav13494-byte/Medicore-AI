"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiClient, ApiError } from "@/lib/api-client";

interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
  role: string;
  hospital_id: string | null;
  is_verified: boolean;
  status: string;
  permissions: string[];
}

interface LoginResponse {
  access_token: string;
  refresh_token: string;
  session_id: string;
  user: UserProfile;
}

interface RegisterResponse {
  user_id: string;
  email: string;
  hospital_id: string;
  role: string;
  status: string;
  verification_token: string;
}

interface RecoveryRequestResponse {
  message: string;
  reset_token?: string | null;
}

type AuthTab = "login" | "register" | "verify" | "recover";

const ROLE_OPTIONS = [
  { value: "patient", label: "Patient" },
  { value: "doctor", label: "Doctor" },
  { value: "nurse", label: "Nurse" },
  { value: "receptionist", label: "Receptionist" },
  { value: "pharmacist", label: "Pharmacist" },
  { value: "lab_technician", label: "Lab Technician" },
  { value: "hospital_admin", label: "Hospital Admin" },
];

export default function AuthPortalPage() {
  const [activeTab, setActiveTab] = useState<AuthTab>("login");
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Login state
  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");

  // Register state
  const [regEmail, setRegEmail] = useState("");
  const [regPassword, setRegPassword] = useState("");
  const [regFullName, setRegFullName] = useState("");
  const [regHospitalSlug, setRegHospitalSlug] = useState("medicore-demo");
  const [regRole, setRegRole] = useState("patient");

  // Verify state
  const [verifyEmail, setVerifyEmail] = useState("");
  const [verifyToken, setVerifyToken] = useState("");

  // Recovery state
  const [recoverEmail, setRecoverEmail] = useState("");
  const [recoverToken, setRecoverToken] = useState("");
  const [recoverNewPassword, setRecoverNewPassword] = useState("");

  // Authenticated profile state
  const [currentUser, setCurrentUser] = useState<UserProfile | null>(null);

  useEffect(() => {
    const token = apiClient.getAccessToken();
    if (!token) return;
    apiClient
      .get<UserProfile>("/v1/users/me")
      .then((profile) => setCurrentUser(profile))
      .catch(() => {
        apiClient.clearAuthTokens();
      });
  }, []);

  function resetMessages() {
    setStatusMessage(null);
    setErrorMessage(null);
  }

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    resetMessages();
    setBusy(true);
    try {
      const res = await apiClient.post<LoginResponse>(
        "/v1/auth/login",
        { email: loginEmail, password: loginPassword },
        { skipAuth: true },
      );
      apiClient.setAuthTokens({
        accessToken: res.access_token,
        refreshToken: res.refresh_token,
      });
      setCurrentUser(res.user);
      setStatusMessage(`Signed in as ${res.user.full_name} (${res.user.role}).`);
    } catch (err) {
      setErrorMessage(err instanceof ApiError ? err.message : "Login failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleRegister(e: React.FormEvent) {
    e.preventDefault();
    resetMessages();
    setBusy(true);
    try {
      const res = await apiClient.post<RegisterResponse>(
        "/v1/auth/register",
        {
          email: regEmail,
          password: regPassword,
          full_name: regFullName,
          hospital_id: regHospitalSlug,
          role: regRole,
        },
        { skipAuth: true },
      );
      setVerifyEmail(res.email);
      setVerifyToken(res.verification_token);
      setActiveTab("verify");
      setStatusMessage(
        `Registered ${res.email} (${res.role}). Verification token pre-filled below.`,
      );
    } catch (err) {
      setErrorMessage(err instanceof ApiError ? err.message : "Registration failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleVerify(e: React.FormEvent) {
    e.preventDefault();
    resetMessages();
    setBusy(true);
    try {
      await apiClient.post(
        "/v1/auth/verify",
        { email: verifyEmail, verification_token: verifyToken },
        { skipAuth: true },
      );
      setLoginEmail(verifyEmail);
      setActiveTab("login");
      setStatusMessage(`Account ${verifyEmail} verified! You can now sign in.`);
    } catch (err) {
      setErrorMessage(err instanceof ApiError ? err.message : "Verification failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleRecoveryRequest() {
    resetMessages();
    setBusy(true);
    try {
      const res = await apiClient.post<RecoveryRequestResponse>(
        "/v1/auth/password-recovery/request",
        { email: recoverEmail },
        { skipAuth: true },
      );
      if (res.reset_token) {
        setRecoverToken(res.reset_token);
      }
      setStatusMessage(res.message);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError ? err.message : "Password recovery request failed",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleRecoveryConfirm(e: React.FormEvent) {
    e.preventDefault();
    resetMessages();
    setBusy(true);
    try {
      await apiClient.post(
        "/v1/auth/password-recovery/confirm",
        {
          email: recoverEmail,
          reset_token: recoverToken,
          new_password: recoverNewPassword,
        },
        { skipAuth: true },
      );
      setLoginEmail(recoverEmail);
      setActiveTab("login");
      setStatusMessage("Password reset complete and active sessions revoked.");
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError ? err.message : "Password reset failed",
      );
    } finally {
      setBusy(false);
    }
  }

  function handleSignOut() {
    apiClient.clearAuthTokens();
    setCurrentUser(null);
    setStatusMessage("Signed out.");
  }

  const navItems = [
    {
      label: "Tenant Governance",
      perm: "tenants:manage",
      href: "/dashboard",
      desc: "Provision & isolate hospital tenants",
    },
    {
      label: "Clinical EMR",
      perm: "medical_records:read",
      href: "/dashboard",
      desc: "Versioned patient medical records",
    },
    {
      label: "Patient Directory",
      perm: "patients:read",
      href: "/dashboard",
      desc: "Hospital-scoped patient records",
    },
    {
      label: "Audit Trail",
      perm: "audit:read",
      href: "/dashboard",
      desc: "Immutable compliance audit logs",
    },
    {
      label: "My Profile & Sessions",
      perm: "own_profile:read",
      href: "/dashboard",
      desc: "Manage profile & active JWT sessions",
    },
  ];

  return (
    <main className="mx-auto min-h-screen max-w-4xl bg-background p-8 font-sans">
      <div className="mb-6 flex items-center justify-between border-b pb-4">
        <div>
          <h1 className="text-2xl font-bold text-foreground">
            MediCore Health — Authentication &amp; RBAC Portal
          </h1>
          <p className="text-sm text-muted-foreground">
            Multi-tenant hospital access, JWT session management, and 8-role RBAC
          </p>
        </div>
        <div className="flex gap-3">
          <Link
            href="/"
            className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
          >
            System Status
          </Link>
          <Link
            href="/dashboard"
            className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            Role Workspace
          </Link>
        </div>
      </div>

      {statusMessage && (
        <div
          data-testid="auth-status-banner"
          className="mb-4 rounded-md border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-900"
        >
          {statusMessage}
        </div>
      )}
      {errorMessage && (
        <div
          data-testid="auth-error-banner"
          className="mb-4 rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900"
        >
          {errorMessage}
        </div>
      )}

      {currentUser && (
        <section
          data-testid="authenticated-role-panel"
          className="mb-8 rounded-lg border bg-card p-6 shadow-sm"
        >
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="text-lg font-semibold">
                Signed in as {currentUser.full_name}
              </h2>
              <p className="text-sm text-muted-foreground">
                Role: <strong data-testid="current-user-role">{currentUser.role}</strong>{" "}
                | Tenant:{" "}
                <code className="rounded bg-muted px-1 py-0.5 text-xs">
                  {currentUser.hospital_id ?? "platform"}
                </code>
              </p>
            </div>
            <button
              type="button"
              onClick={handleSignOut}
              className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
            >
              Sign Out
            </button>
          </div>

          <div className="mt-4">
            <h3 className="text-sm font-medium text-muted-foreground">
              Role-Gated Navigation
            </h3>
            <div className="mt-2 grid gap-3 sm:grid-cols-2">
              {navItems
                .filter((item) => currentUser.permissions.includes(item.perm))
                .map((item) => (
                  <Link
                    key={item.label}
                    href={item.href}
                    className="rounded-md border p-3 transition hover:bg-muted"
                  >
                    <div className="font-medium">{item.label}</div>
                    <div className="text-xs text-muted-foreground">{item.desc}</div>
                  </Link>
                ))}
            </div>
          </div>
        </section>
      )}

      <div className="mb-4 flex gap-2 border-b pb-2">
        {(
          [
            ["login", "Sign In"],
            ["register", "Register"],
            ["verify", "Verify Account"],
            ["recover", "Password Recovery"],
          ] as const
        ).map(([tab, label]) => (
          <button
            key={tab}
            type="button"
            data-testid={`tab-${tab}`}
            onClick={() => {
              resetMessages();
              setActiveTab(tab);
            }}
            className={`rounded-md px-3 py-1.5 text-sm font-medium ${
              activeTab === tab
                ? "bg-primary text-primary-foreground"
                : "border hover:bg-muted"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {activeTab === "login" && (
        <form onSubmit={handleLogin} className="space-y-4 rounded-lg border p-6">
          <h2 className="text-lg font-semibold">Sign In with JWT</h2>
          <div>
            <label className="block text-sm font-medium">Email</label>
            <input
              type="email"
              required
              value={loginEmail}
              onChange={(e) => setLoginEmail(e.target.value)}
              placeholder="doctor@medicore.local"
              className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label className="block text-sm font-medium">Password</label>
            <input
              type="password"
              required
              value={loginPassword}
              onChange={(e) => setLoginPassword(e.target.value)}
              className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
            />
          </div>
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
          >
            {busy ? "Signing in..." : "Sign In"}
          </button>
        </form>
      )}

      {activeTab === "register" && (
        <form onSubmit={handleRegister} className="space-y-4 rounded-lg border p-6">
          <h2 className="text-lg font-semibold">Register Hospital Account</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="block text-sm font-medium">Full Name</label>
              <input
                type="text"
                required
                value={regFullName}
                onChange={(e) => setRegFullName(e.target.value)}
                placeholder="Jane Doe"
                className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="block text-sm font-medium">Email</label>
              <input
                type="email"
                required
                value={regEmail}
                onChange={(e) => setRegEmail(e.target.value)}
                placeholder="jane@medicore.local"
                className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="block text-sm font-medium">Hospital Tenant Slug</label>
              <input
                type="text"
                required
                value={regHospitalSlug}
                onChange={(e) => setRegHospitalSlug(e.target.value)}
                className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="block text-sm font-medium">RBAC Role</label>
              <select
                value={regRole}
                onChange={(e) => setRegRole(e.target.value)}
                className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
              >
                {ROLE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div>
            <label className="block text-sm font-medium">Password (min 8 chars)</label>
            <input
              type="password"
              required
              minLength={8}
              value={regPassword}
              onChange={(e) => setRegPassword(e.target.value)}
              className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
            />
          </div>
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
          >
            {busy ? "Registering..." : "Create Account"}
          </button>
        </form>
      )}

      {activeTab === "verify" && (
        <form onSubmit={handleVerify} className="space-y-4 rounded-lg border p-6">
          <h2 className="text-lg font-semibold">Verify Account</h2>
          <div>
            <label className="block text-sm font-medium">Email</label>
            <input
              type="email"
              required
              value={verifyEmail}
              onChange={(e) => setVerifyEmail(e.target.value)}
              className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label className="block text-sm font-medium">Verification Token</label>
            <input
              type="text"
              required
              value={verifyToken}
              onChange={(e) => setVerifyToken(e.target.value)}
              className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
            />
          </div>
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
          >
            {busy ? "Verifying..." : "Verify Account"}
          </button>
        </form>
      )}

      {activeTab === "recover" && (
        <form onSubmit={handleRecoveryConfirm} className="space-y-4 rounded-lg border p-6">
          <h2 className="text-lg font-semibold">Password Recovery</h2>
          <div className="flex gap-2">
            <input
              type="email"
              required
              value={recoverEmail}
              onChange={(e) => setRecoverEmail(e.target.value)}
              placeholder="Account email"
              className="flex-1 rounded-md border px-3 py-2 text-sm"
            />
            <button
              type="button"
              disabled={busy || !recoverEmail}
              onClick={handleRecoveryRequest}
              className="rounded-md border px-3 py-2 text-sm font-medium hover:bg-muted disabled:opacity-50"
            >
              Request Reset Token
            </button>
          </div>
          <div>
            <label className="block text-sm font-medium">Reset Token</label>
            <input
              type="text"
              required
              value={recoverToken}
              onChange={(e) => setRecoverToken(e.target.value)}
              className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label className="block text-sm font-medium">New Password</label>
            <input
              type="password"
              required
              minLength={8}
              value={recoverNewPassword}
              onChange={(e) => setRecoverNewPassword(e.target.value)}
              className="mt-1 w-full rounded-md border px-3 py-2 text-sm"
            />
          </div>
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
          >
            {busy ? "Updating..." : "Confirm Password Reset"}
          </button>
        </form>
      )}
    </main>
  );
}
