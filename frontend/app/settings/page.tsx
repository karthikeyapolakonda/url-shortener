"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { DatabaseZap, LogOut, RefreshCw, ServerCog } from "lucide-react";
import toast from "react-hot-toast";

import { AppShell } from "@/components/layout/AppShell";
import { HealthCard } from "@/components/ops/HealthCard";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Skeleton } from "@/components/ui/Skeleton";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { useAuth } from "@/contexts/AuthContext";
import { ApiError, API_BASE_URL } from "@/lib/api";
import { getHealth, getLiveHealth, getMetrics, getReadyHealth } from "@/services/ops";
import type { HealthCheck } from "@/types/api";

function metricSummary(metrics: string | null): { requestMetric: boolean; latencyMetric: boolean; lines: number } {
  if (!metrics) return { requestMetric: false, latencyMetric: false, lines: 0 };
  return {
    requestMetric: metrics.includes("http_requests_total"),
    latencyMetric: metrics.includes("http_request_duration_seconds"),
    lines: metrics.split("\n").filter(Boolean).length,
  };
}

export default function SettingsPage() {
  const { logout } = useAuth();
  const [health, setHealth] = useState<HealthCheck | null>(null);
  const [live, setLive] = useState<HealthCheck | null>(null);
  const [ready, setReady] = useState<HealthCheck | null>(null);
  const [metrics, setMetrics] = useState<string | null>(null);
  const [opsError, setOpsError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const metricsInfo = useMemo(() => metricSummary(metrics), [metrics]);

  const loadOps = useCallback(async () => {
    setLoading(true);
    setOpsError(null);
    try {
      const [healthResult, liveResult, readyResult] = await Promise.allSettled([
        getHealth(),
        getLiveHealth(),
        getReadyHealth(),
      ]);

      if (healthResult.status === "fulfilled") setHealth(healthResult.value);
      if (liveResult.status === "fulfilled") setLive(liveResult.value);
      if (readyResult.status === "fulfilled") setReady(readyResult.value);
      if ([healthResult, liveResult, readyResult].some((result) => result.status === "rejected")) {
        setOpsError("Some backend checks did not respond. Refresh to retry.");
      }

      const metricsResult = await getMetrics().catch((error) => {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      });
      setMetrics(metricsResult);
    } catch (error) {
      const message = error instanceof ApiError ? error.message : "Could not load backend status.";
      setOpsError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOps();
  }, [loadOps]);

  return (
    <AppShell title="Settings" eyebrow="Operations">
      <div className="space-y-6">
        <section className="glass-panel rounded-lg p-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <h2 className="text-lg font-semibold tracking-normal">Environment</h2>
              <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                All API calls use NEXT_PUBLIC_API_URL.
              </p>
            </div>
            <Button variant="secondary" onClick={loadOps} loading={loading}>
              <RefreshCw className="h-4 w-4" aria-hidden />
              Refresh status
            </Button>
          </div>
          <div className="mt-5 rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] p-4">
            <p className="text-sm text-[var(--muted-foreground)]">API base URL</p>
            <p className="mt-2 break-all font-mono text-sm">{API_BASE_URL}</p>
          </div>
          {opsError ? (
            <div className="mt-4 rounded-lg border border-[var(--warning-border)] bg-[var(--warning-soft)] p-4 text-sm text-[var(--warning)]">
              {opsError}
            </div>
          ) : null}
        </section>

        <section>
          <div className="mb-3 flex items-center gap-2">
            <ServerCog className="h-5 w-5 text-[var(--accent)]" aria-hidden />
            <h2 className="text-lg font-semibold tracking-normal">Health checks</h2>
          </div>
          {loading && !health && !live && !ready ? (
            <div className="grid gap-4 md:grid-cols-3">
              <Skeleton className="h-36" />
              <Skeleton className="h-36" />
              <Skeleton className="h-36" />
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-3">
              <HealthCard title="/health" health={health} />
              <HealthCard title="/health/live" health={live} />
              <HealthCard title="/health/ready" health={ready} />
            </div>
          )}
        </section>

        <section className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
          <div className="flex items-start justify-between gap-4">
            <div>
              <div className="flex items-center gap-2">
                <DatabaseZap className="h-5 w-5 text-[var(--blue)]" aria-hidden />
                <h2 className="text-lg font-semibold tracking-normal">Metrics</h2>
              </div>
              <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                Prometheus metrics are read from /metrics when enabled by the backend.
              </p>
            </div>
            <Badge tone={metrics ? "success" : "warning"}>{metrics ? "available" : "not loaded"}</Badge>
          </div>
          <div className="mt-5 grid gap-3 sm:grid-cols-3">
            <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] p-4">
              <p className="text-sm text-[var(--muted-foreground)]">Metric lines</p>
              <p className="mt-2 text-2xl font-semibold">{metricsInfo.lines}</p>
            </div>
            <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] p-4">
              <p className="text-sm text-[var(--muted-foreground)]">Requests counter</p>
              <Badge tone={metricsInfo.requestMetric ? "success" : "neutral"}>
                {metricsInfo.requestMetric ? "present" : "missing"}
              </Badge>
            </div>
            <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] p-4">
              <p className="text-sm text-[var(--muted-foreground)]">Latency histogram</p>
              <Badge tone={metricsInfo.latencyMetric ? "success" : "neutral"}>
                {metricsInfo.latencyMetric ? "present" : "missing"}
              </Badge>
            </div>
          </div>
        </section>

        <section className="grid gap-4 md:grid-cols-2">
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
            <h2 className="text-lg font-semibold tracking-normal">Appearance</h2>
            <p className="mt-1 text-sm text-[var(--muted-foreground)]">Switch between dark and light mode.</p>
            <div className="mt-4">
              <ThemeToggle />
            </div>
          </div>
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
            <h2 className="text-lg font-semibold tracking-normal">Session</h2>
            <p className="mt-1 text-sm text-[var(--muted-foreground)]">
              Logout clears the persisted JWT locally. The backend does not expose a logout endpoint.
            </p>
            <Button variant="danger" className="mt-4" onClick={() => logout()}>
              <LogOut className="h-4 w-4" aria-hidden />
              Log out
            </Button>
          </div>
        </section>
      </div>
    </AppShell>
  );
}
