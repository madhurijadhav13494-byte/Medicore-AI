import Link from "next/link";
import { SystemStatus } from "@/components/system-status";
import { cn } from "@/lib/utils";

export default function HomePage() {
  return (
    <main className={cn("mx-auto min-h-screen max-w-5xl bg-background p-8 font-sans")}>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight text-foreground">
            MediCore Health
          </h1>
          <p className="mt-2 text-muted-foreground">
            Multi-tenant healthcare AI platform with hospital-isolated PostgreSQL,
            pgvector, and Redis infrastructure.
          </p>
        </div>
        <nav className="flex items-center gap-3" aria-label="Primary Navigation">
          <Link
            href="/login"
            data-testid="nav-auth-portal"
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            Sign In / Register
          </Link>
          <Link
            href="/dashboard"
            data-testid="nav-role-workspace"
            className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
          >
            Role Workspace
          </Link>
          <Link
            href="/admin/staff"
            data-testid="nav-admin-staff"
            className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
          >
            Admin Staff &amp; Audit
          </Link>
          <Link
            href="/patients"
            data-testid="nav-patients"
            className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
          >
            Patients &amp; Timeline
          </Link>
          <Link
            href="/clinical/appointments-emr"
            data-testid="nav-clinical-appointments"
            className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
          >
            Appointments &amp; EMR
          </Link>
        </nav>
      </div>
      <SystemStatus />
    </main>
  );
}
