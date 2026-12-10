"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Cpu,
  Database,
  GitBranch,
  HardDrive,
  Layers,
  RefreshCw,
  Server,
  ShieldCheck,
} from "lucide-react";
import { apiClient } from "@/lib/api-client";

interface DatabaseStatus {
  status: "ok" | "error";
  dialect: string;
  pgvector_enabled: boolean;
  pgvector_version: string | null;
  error?: string;
}

interface CacheStatus {
  status: "ok" | "error";
  namespaces?: string[];
  error?: string;
}

interface StorageStatus {
  status: "ok" | "error";
  bucket?: string;
  encryption?: string;
  error?: string;
}

interface MigrationStatus {
  status: "ok" | "pending" | "error";
  current_revision: string | null;
  error?: string;
}

interface WorkerStatus {
  status: "ok" | "offline" | "error";
  backend?: string;
  queue_name?: string;
  max_tries?: number;
  pending_jobs?: number;
  dlq_depth?: number;
  worker_id?: string | null;
  last_heartbeat?: string | null;
  error?: string;
}

interface FoundationStatus {
  logging: string;
  tenancy: string;
  rbac_roles: number;
  audit: string;
  audit_events: number;
  registered_models?: string[];
  metrics: {
    total_requests: number;
    error_count: number;
    avg_latency_ms: number;
  };
}

interface SystemStatusPayload {
  status: "ok" | "degraded";
  service: string;
  version: string;
  environment: string;
  database: DatabaseStatus;
  migrations?: MigrationStatus;
  cache: CacheStatus;
  storage?: StorageStatus;
  worker?: WorkerStatus;
  foundation?: FoundationStatus;
}

function StatusBadge({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span
      className={
        ok
          ? "inline-flex items-center rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-medium text-emerald-800"
          : "inline-flex items-center rounded-full bg-red-100 px-2.5 py-0.5 text-xs font-medium text-red-800"
      }
    >
      {label}
    </span>
  );
}

export function SystemStatus() {
  const { data, error, isLoading, isFetching, refetch } = useQuery({
    queryKey: ["system-status"],
    queryFn: () =>
      apiClient.get<SystemStatusPayload>("/v1/status", { skipAuth: true }),
  });

  const loading = isLoading || isFetching;
  const errorMessage =
    error instanceof Error
      ? error.message
      : error
        ? "Unable to reach backend status"
        : null;

  return (
    <section
      aria-label="Platform Infrastructure Status"
      className="mt-8 rounded-lg border bg-card p-6 text-card-foreground shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold">Live Infrastructure Status</h2>
          <p className="text-sm text-muted-foreground">
            Real-time connectivity for backend API, PostgreSQL + pgvector,
            Redis cache, and S3 object storage.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <span
            data-testid="status-api-client"
            className="inline-flex items-center rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-blue-700"
          >
            React Query + JWT Refresh
          </span>
          <button
            type="button"
            onClick={() => void refetch()}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-accent disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {errorMessage && (
        <div
          role="alert"
          className="mt-4 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800"
        >
          Backend unreachable: {errorMessage}
        </div>
      )}

      {loading && !data && (
        <p className="mt-4 text-sm text-muted-foreground">
          Checking backend services...
        </p>
      )}

      {data && (
        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <div className="rounded-md border p-4" data-testid="status-backend">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-medium">
                <Server className="h-4 w-4 text-muted-foreground" />
                Backend API
              </span>
              <StatusBadge
                ok={data.status === "ok"}
                label={data.status === "ok" ? "Online" : "Degraded"}
              />
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {data.service} v{data.version} ({data.environment})
            </p>
          </div>

          <div className="rounded-md border p-4" data-testid="status-database">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-medium">
                <Database className="h-4 w-4 text-muted-foreground" />
                PostgreSQL
              </span>
              <StatusBadge
                ok={data.database.status === "ok"}
                label={
                  data.database.status === "ok" ? "Connected" : "Disconnected"
                }
              />
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {data.database.error || data.database.dialect}
            </p>
          </div>

          <div className="rounded-md border p-4" data-testid="status-pgvector">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-medium">
                <Cpu className="h-4 w-4 text-muted-foreground" />
                pgvector
              </span>
              <StatusBadge
                ok={data.database.pgvector_enabled}
                label={data.database.pgvector_enabled ? "Enabled" : "Missing"}
              />
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {data.database.pgvector_version
                ? `Extension v${data.database.pgvector_version}`
                : "Vector extension unavailable"}
            </p>
          </div>

          <div className="rounded-md border p-4" data-testid="status-cache">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-medium">
                <Activity className="h-4 w-4 text-muted-foreground" />
                Redis Cache
              </span>
              <StatusBadge
                ok={data.cache.status === "ok"}
                label={data.cache.status === "ok" ? "Connected" : "Disconnected"}
              />
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {data.cache.error ||
                (data.cache.namespaces?.length
                  ? `Stores: ${data.cache.namespaces.join(", ")}`
                  : "Session, cache & queue store")}
            </p>
          </div>

          <div className="rounded-md border p-4" data-testid="status-storage">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-medium">
                <HardDrive className="h-4 w-4 text-muted-foreground" />
                Object Storage
              </span>
              <StatusBadge
                ok={data.storage?.status === "ok"}
                label={
                  data.storage?.status === "ok" ? "Connected" : "Disconnected"
                }
              />
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {data.storage?.error ||
                (data.storage?.bucket
                  ? `${data.storage.bucket} (${data.storage.encryption ?? "AES256"})`
                  : "Tenant-scoped S3 storage")}
            </p>
          </div>

          <div className="rounded-md border p-4" data-testid="status-migrations">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-medium">
                <GitBranch className="h-4 w-4 text-muted-foreground" />
                Migrations
              </span>
              <StatusBadge
                ok={data.migrations?.status === "ok"}
                label={
                  data.migrations?.status === "ok"
                    ? "Applied"
                    : data.migrations?.status === "pending"
                      ? "Pending"
                      : "Error"
                }
              />
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {data.migrations?.current_revision
                ? `Revision: ${data.migrations.current_revision}`
                : data.migrations?.error || "No revision applied"}
            </p>
          </div>

          <div className="rounded-md border p-4" data-testid="status-worker">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 text-sm font-medium">
                <Layers className="h-4 w-4 text-muted-foreground" />
                Background Worker
              </span>
              <StatusBadge
                ok={data.worker?.status === "ok"}
                label={data.worker?.status === "ok" ? "Online" : "Offline"}
              />
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {data.worker?.error ||
                `ARQ · Queue: ${data.worker?.queue_name ?? "medicore:queue:arq"} · Retries: ${data.worker?.max_tries ?? 3} · Pending: ${data.worker?.pending_jobs ?? 0} · DLQ: ${data.worker?.dlq_depth ?? 0}`}
            </p>
          </div>

          {data.foundation && (
            <div className="rounded-md border p-4 sm:col-span-2 lg:col-span-3" data-testid="status-foundation">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-2 text-sm font-medium">
                  <ShieldCheck className="h-4 w-4 text-muted-foreground" />
                  Security, Tenancy &amp; Observability
                </span>
                <StatusBadge
                  ok={data.foundation.rbac_roles === 8}
                  label={`${data.foundation.rbac_roles} RBAC Roles`}
                />
              </div>
              <p className="mt-2 text-xs text-muted-foreground">
                Logging: {data.foundation.logging} · Tenancy: {data.foundation.tenancy} · Audit:{" "}
                {data.foundation.audit} ({data.foundation.audit_events} events) · Requests:{" "}
                {data.foundation.metrics.total_requests} (avg{" "}
                {data.foundation.metrics.avg_latency_ms}ms)
              </p>
              {data.foundation.registered_models &&
                data.foundation.registered_models.length > 0 && (
                  <p className="mt-1 text-xs text-muted-foreground">
                    ORM Models: {data.foundation.registered_models.join(", ")}
                  </p>
                )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
