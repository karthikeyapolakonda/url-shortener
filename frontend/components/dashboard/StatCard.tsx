import { ArrowDownRight, ArrowUpRight } from "lucide-react";

import { cn } from "@/utils/cn";

export function StatCard({
  label,
  value,
  helper,
  trend,
}: {
  label: string;
  value: string;
  helper: string;
  trend?: "up" | "down" | "flat";
}) {
  const TrendIcon = trend === "down" ? ArrowDownRight : ArrowUpRight;

  return (
    <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5 shadow-sm backdrop-blur-xl">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm text-[var(--muted-foreground)]">{label}</p>
          <p className="mt-2 text-3xl font-semibold tracking-normal">{value}</p>
        </div>
        {trend && trend !== "flat" ? (
          <span
            className={cn(
              "inline-flex h-8 w-8 items-center justify-center rounded-lg",
              trend === "up" ? "bg-[var(--success-soft)] text-[var(--success)]" : "bg-[var(--danger-soft)] text-[var(--danger)]",
            )}
          >
            <TrendIcon className="h-4 w-4" aria-hidden />
          </span>
        ) : null}
      </div>
      <p className="mt-3 text-sm text-[var(--muted-foreground)]">{helper}</p>
    </div>
  );
}
