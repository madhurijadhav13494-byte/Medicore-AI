import { cn } from "@/lib/utils";

export default function HomePage() {
  return (
    <main className={cn("min-h-screen bg-background p-8 font-sans")}>
      <h1 className="text-3xl font-bold tracking-tight text-foreground">
        MediCore AI
      </h1>
      <p className="mt-2 text-muted-foreground">
        Multi-tenant healthcare AI platform initialized.
      </p>
    </main>
  );
}
