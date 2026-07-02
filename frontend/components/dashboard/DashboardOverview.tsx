import { StatCard } from "@/components/dashboard/StatCard";
import { formatNumber, isExpired } from "@/lib/format";
import type { LinkOut } from "@/types/api";

export function DashboardOverview({ links, total }: { links: LinkOut[]; total: number }) {
  const totalClicks = links.reduce((sum, link) => sum + link.clicks, 0);
  const activeLinks = links.filter((link) => link.is_active && !isExpired(link.expires_at)).length;
  const expiringLinks = links.filter((link) => {
    if (!link.expires_at || isExpired(link.expires_at)) return false;
    const days = (new Date(link.expires_at).getTime() - Date.now()) / 86_400_000;
    return days <= 30;
  }).length;

  return (
    <div className="grid gap-4 md:grid-cols-3">
      <StatCard
        label="Total links"
        value={formatNumber(total)}
        helper={`${formatNumber(links.length)} loaded on this page`}
        trend="flat"
      />
      <StatCard
        label="Clicks on loaded links"
        value={formatNumber(totalClicks)}
        helper={`${formatNumber(activeLinks)} active links in view`}
        trend={totalClicks > 0 ? "up" : "flat"}
      />
      <StatCard
        label="Expiring soon"
        value={formatNumber(expiringLinks)}
        helper="Links in this page expiring within 30 days"
        trend={expiringLinks > 0 ? "down" : "flat"}
      />
    </div>
  );
}
