"use client";

import { RefreshCw, UserRound } from "lucide-react";
import toast from "react-hot-toast";

import { AppShell } from "@/components/layout/AppShell";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { useAuth } from "@/contexts/AuthContext";
import { ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";

export default function ProfilePage() {
  const { user, refreshUser, tokenExpiresAt } = useAuth();

  const refresh = async () => {
    try {
      await refreshUser();
      toast.success("Profile refreshed.");
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not refresh profile.");
    }
  };

  return (
    <AppShell title="Profile" eyebrow="Current user">
      <section className="glass-panel rounded-lg p-6">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="flex items-start gap-4">
            <div className="flex h-12 w-12 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
              <UserRound className="h-6 w-6" aria-hidden />
            </div>
            <div>
              <h2 className="text-2xl font-semibold tracking-normal">{user?.email}</h2>
              <p className="mt-1 text-sm text-[var(--muted-foreground)]">Loaded from GET /api/auth/me.</p>
            </div>
          </div>
          <Button variant="secondary" onClick={refresh}>
            <RefreshCw className="h-4 w-4" aria-hidden />
            Refresh
          </Button>
        </div>

        <div className="mt-8 grid gap-4 md:grid-cols-4">
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
            <p className="text-sm text-[var(--muted-foreground)]">User ID</p>
            <p className="mt-2 font-mono text-lg">{user?.id}</p>
          </div>
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
            <p className="text-sm text-[var(--muted-foreground)]">Status</p>
            <div className="mt-2">
              <Badge tone={user?.is_active ? "success" : "danger"}>{user?.is_active ? "Active" : "Inactive"}</Badge>
            </div>
          </div>
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
            <p className="text-sm text-[var(--muted-foreground)]">Created</p>
            <p className="mt-2 text-sm font-medium">{user ? formatDateTime(user.created_at) : "-"}</p>
          </div>
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
            <p className="text-sm text-[var(--muted-foreground)]">JWT expires</p>
            <p className="mt-2 text-sm font-medium">
              {tokenExpiresAt ? formatDateTime(new Date(tokenExpiresAt).toISOString()) : "-"}
            </p>
          </div>
        </div>
      </section>
    </AppShell>
  );
}
