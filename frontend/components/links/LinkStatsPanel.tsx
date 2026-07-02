"use client";

import Link from "next/link";
import { Copy, ExternalLink, RefreshCw, Trash2 } from "lucide-react";
import toast from "react-hot-toast";

import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { LinkAnalyticsChart } from "@/components/links/LinkAnalyticsChart";
import { expiryLabel, formatDateTime, formatNumber, isExpired, shortUrlDisplay } from "@/lib/format";
import type { LinkOut } from "@/types/api";

function daysSince(iso: string): number {
  return Math.max(1, Math.ceil((Date.now() - new Date(iso).getTime()) / 86_400_000));
}

export function LinkStatsPanel({
  link,
  loading,
  onRefresh,
  onDelete,
}: {
  link: LinkOut;
  loading: boolean;
  onRefresh: () => void;
  onDelete: () => Promise<void>;
}) {
  const expired = isExpired(link.expires_at);
  const ageDays = daysSince(link.created_at);
  const clicksPerDay = link.clicks / ageDays;
  const statusTone = expired || !link.is_active ? "danger" : "success";

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link.short_url);
      toast.success("Short link copied.");
    } catch {
      toast.error("Clipboard unavailable in this browser.");
    }
  };

  return (
    <div className="space-y-6">
      <section className="glass-panel rounded-lg p-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <Badge tone={statusTone}>{expired ? "Expired" : link.is_active ? "Active" : "Inactive"}</Badge>
              <Badge tone={link.expires_at ? "warning" : "success"}>{expiryLabel(link.expires_at)}</Badge>
            </div>
            <h2 className="font-mono text-3xl font-semibold tracking-normal text-[var(--accent)]">
              {link.short_code}
            </h2>
            <a
              href={link.short_url}
              target="_blank"
              rel="noreferrer"
              className="mt-2 inline-flex max-w-full items-center gap-2 truncate text-sm text-[var(--muted-foreground)] hover:text-[var(--accent)]"
            >
              {shortUrlDisplay(link.short_url)}
              <ExternalLink className="h-4 w-4 shrink-0" aria-hidden />
            </a>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={copy}>
              <Copy className="h-4 w-4" aria-hidden />
              Copy
            </Button>
            <Button variant="secondary" onClick={onRefresh} loading={loading}>
              <RefreshCw className="h-4 w-4" aria-hidden />
              Refresh
            </Button>
            <Button variant="danger" onClick={onDelete}>
              <Trash2 className="h-4 w-4" aria-hidden />
              Delete
            </Button>
          </div>
        </div>
      </section>

      <div className="grid gap-4 md:grid-cols-3">
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
          <p className="text-sm text-[var(--muted-foreground)]">Total clicks</p>
          <p className="mt-2 text-3xl font-semibold">{formatNumber(link.clicks)}</p>
          <p className="mt-2 text-sm text-[var(--muted-foreground)]">Recorded by the redirect endpoint.</p>
        </div>
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
          <p className="text-sm text-[var(--muted-foreground)]">Average clicks/day</p>
          <p className="mt-2 text-3xl font-semibold">{clicksPerDay.toFixed(clicksPerDay >= 10 ? 0 : 1)}</p>
          <p className="mt-2 text-sm text-[var(--muted-foreground)]">Derived from creation date and total clicks.</p>
        </div>
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
          <p className="text-sm text-[var(--muted-foreground)]">Link age</p>
          <p className="mt-2 text-3xl font-semibold">{formatNumber(ageDays)}d</p>
          <p className="mt-2 text-sm text-[var(--muted-foreground)]">Created {formatDateTime(link.created_at)}.</p>
        </div>
      </div>

      <section className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
        <h3 className="text-lg font-semibold tracking-normal">Destination</h3>
        <div className="mt-4 rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] p-4">
          <a
            href={link.original_url}
            target="_blank"
            rel="noreferrer"
            className="break-all font-mono text-sm text-[var(--accent)] hover:underline"
          >
            {link.original_url}
          </a>
        </div>
      </section>

      <LinkAnalyticsChart link={link} />

      <section className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
        <h3 className="text-lg font-semibold tracking-normal">Backend analytics contract</h3>
        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] p-4">
            <p className="text-sm font-medium">Redirect tracking</p>
            <p className="mt-1 text-sm leading-6 text-[var(--muted-foreground)]">
              Public visits hit <span className="font-mono">GET /{link.short_code}</span>, then the backend records a click event and increments this count.
            </p>
          </div>
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] p-4">
            <p className="text-sm font-medium">Stats endpoint</p>
            <p className="mt-1 text-sm leading-6 text-[var(--muted-foreground)]">
              This page reads <span className="font-mono">GET /api/links/{link.short_code}</span> with your bearer token.
            </p>
          </div>
        </div>
      </section>

      <Link href="/dashboard" className="inline-flex text-sm font-medium text-[var(--accent)] hover:underline">
        Back to dashboard
      </Link>
    </div>
  );
}
