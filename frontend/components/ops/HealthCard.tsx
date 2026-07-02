import { AlertCircle, CheckCircle2 } from "lucide-react";

import { Badge } from "@/components/ui/Badge";
import type { HealthCheck } from "@/types/api";

export function HealthCard({
  title,
  health,
}: {
  title: string;
  health: HealthCheck | null;
}) {
  const ok = health?.status === "ok";

  return (
    <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          {ok ? (
            <CheckCircle2 className="h-5 w-5 text-[var(--success)]" aria-hidden />
          ) : (
            <AlertCircle className="h-5 w-5 text-[var(--warning)]" aria-hidden />
          )}
          <h3 className="font-semibold tracking-normal">{title}</h3>
        </div>
        <Badge tone={ok ? "success" : "warning"}>{health?.status ?? "unknown"}</Badge>
      </div>
      <div className="mt-4 space-y-2">
        {health
          ? Object.entries(health.checks).map(([name, value]) => (
              <div key={name} className="flex items-center justify-between gap-3 text-sm">
                <span className="capitalize text-[var(--muted-foreground)]">{name}</span>
                <Badge tone={value === "ok" ? "success" : "danger"}>{value}</Badge>
              </div>
            ))
          : (
            <p className="text-sm text-[var(--muted-foreground)]">No response yet.</p>
          )}
      </div>
    </div>
  );
}
