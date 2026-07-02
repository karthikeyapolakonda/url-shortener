import { Activity, BarChart3, Clock3 } from "lucide-react";

import { Badge } from "@/components/ui/Badge";
import { formatNumber, isExpired } from "@/lib/format";
import type { LinkOut } from "@/types/api";

function daysBetween(startIso: string, endMs = Date.now()): number {
  return Math.max(1, Math.ceil((endMs - new Date(startIso).getTime()) / 86_400_000));
}

function clampPercent(value: number): number {
  return Math.max(4, Math.min(100, value));
}

export function LinkAnalyticsChart({ link }: { link: LinkOut }) {
  const ageDays = daysBetween(link.created_at);
  const average = link.clicks / ageDays;
  const benchmark = Math.max(link.clicks, average * 7, 1);
  const clicksWidth = clampPercent((link.clicks / benchmark) * 100);
  const averageWidth = clampPercent(((average * 7) / benchmark) * 100);
  const expired = isExpired(link.expires_at);
  const expiryWidth = link.expires_at
    ? clampPercent(
        ((Date.now() - new Date(link.created_at).getTime()) /
          Math.max(1, new Date(link.expires_at).getTime() - new Date(link.created_at).getTime())) *
          100,
      )
    : 100;

  return (
    <section className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <BarChart3 className="h-5 w-5 text-[var(--accent)]" aria-hidden />
            <h3 className="text-lg font-semibold tracking-normal">Aggregate analytics</h3>
          </div>
          <p className="mt-1 text-sm leading-6 text-[var(--muted-foreground)]">
            Visualized from the stats endpoint: total clicks, creation date, status, and expiration.
          </p>
        </div>
        <Badge tone="accent">Real backend data</Badge>
      </div>

      <div className="mt-5 space-y-4">
        <div>
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="flex items-center gap-2 text-[var(--muted-foreground)]">
              <Activity className="h-4 w-4" aria-hidden />
              Total clicks
            </span>
            <span className="font-medium">{formatNumber(link.clicks)}</span>
          </div>
          <div className="h-3 rounded-full bg-[var(--surface-strong)]">
            <div className="h-3 rounded-full bg-[var(--accent)]" style={{ width: `${clicksWidth}%` }} />
          </div>
        </div>

        <div>
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="flex items-center gap-2 text-[var(--muted-foreground)]">
              <Clock3 className="h-4 w-4" aria-hidden />
              Seven-day run rate
            </span>
            <span className="font-medium">{(average * 7).toFixed(average >= 10 ? 0 : 1)}</span>
          </div>
          <div className="h-3 rounded-full bg-[var(--surface-strong)]">
            <div className="h-3 rounded-full bg-[var(--blue)]" style={{ width: `${averageWidth}%` }} />
          </div>
        </div>

        <div>
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="text-[var(--muted-foreground)]">
              {link.expires_at ? "Expiration progress" : "No expiration configured"}
            </span>
            <span className="font-medium">{link.expires_at ? `${Math.round(expiryWidth)}%` : "Open-ended"}</span>
          </div>
          <div className="h-3 rounded-full bg-[var(--surface-strong)]">
            <div
              className={expired ? "h-3 rounded-full bg-[var(--danger)]" : "h-3 rounded-full bg-[var(--coral)]"}
              style={{ width: `${expiryWidth}%` }}
            />
          </div>
        </div>
      </div>

      <div className="mt-5 rounded-lg border border-dashed border-[var(--border)] bg-[var(--surface-strong)] p-4">
        <p className="text-sm font-medium">Click history</p>
        <p className="mt-1 text-sm leading-6 text-[var(--muted-foreground)]">
          The backend stores click events internally, but it does not expose a click-history endpoint. This UI therefore
          shows aggregate analytics only.
        </p>
      </div>
    </section>
  );
}
