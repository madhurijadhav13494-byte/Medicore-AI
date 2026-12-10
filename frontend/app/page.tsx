import { SystemStatus } from "@/components/system-status";
import { cn } from "@/lib/utils";

export default function HomePage() {
  return (
    <main className={cn("mx-auto min-h-screen max-w-5xl bg-background p-8 font-sans")}>
      <h1 className="text-3xl font-bold tracking-tight text-foreground">
        MediCore AI
      </h1>
      <p className="mt-2 text-muted-foreground">
        Multi-tenant healthcare AI platform with hospital-isolated PostgreSQL,
        pgvector, and Redis infrastructure.
      </p>
      <SystemStatus />
    </main>
  );
}
