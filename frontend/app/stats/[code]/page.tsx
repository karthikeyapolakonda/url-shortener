"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import toast from "react-hot-toast";

import { LinkStatsPanel } from "@/components/links/LinkStatsPanel";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Skeleton } from "@/components/ui/Skeleton";
import { ApiError } from "@/lib/api";
import { deleteLink, getLinkStats } from "@/services/links";
import type { LinkOut } from "@/types/api";

export default function LinkStatsPage() {
  const params = useParams<{ code: string }>();
  const router = useRouter();
  const code = decodeURIComponent(params.code);
  const [link, setLink] = useState<LinkOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const loadStats = useCallback(async () => {
    setLoading(true);
    try {
      const response = await getLinkStats(code);
      setLink(response);
      setNotFound(false);
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        setNotFound(true);
      } else {
        toast.error(error instanceof ApiError ? error.message : "Could not load link stats.");
      }
    } finally {
      setLoading(false);
    }
  }, [code]);

  useEffect(() => {
    void loadStats();
  }, [loadStats]);

  const handleDelete = async () => {
    setDeleting(true);
    try {
      await deleteLink(code);
      toast.success("Link deleted.");
      router.replace("/dashboard");
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not delete link.");
    } finally {
      setDeleting(false);
      setConfirmingDelete(false);
    }
  };

  return (
    <AppShell title="Link statistics" eyebrow={code}>
      {loading && !link ? (
        <div className="space-y-4">
          <Skeleton className="h-40" />
          <div className="grid gap-4 md:grid-cols-3">
            <Skeleton className="h-32" />
            <Skeleton className="h-32" />
            <Skeleton className="h-32" />
          </div>
          <Skeleton className="h-52" />
        </div>
      ) : notFound ? (
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-8 text-center">
          <h2 className="text-2xl font-semibold">Short link not found</h2>
          <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-[var(--muted-foreground)]">
            The backend returned 404 for this account-scoped stats request.
          </p>
          <Button className="mt-5" onClick={() => router.push("/dashboard")}>
            Back to dashboard
          </Button>
        </div>
      ) : link ? (
        <>
          <LinkStatsPanel link={link} loading={loading} onRefresh={loadStats} onDelete={async () => setConfirmingDelete(true)} />
          <ConfirmDialog
            open={confirmingDelete}
            title="Delete short link?"
            description={`This will permanently delete ${code}. Existing short URLs for this code will stop resolving.`}
            confirmLabel="Delete link"
            loading={deleting}
            onCancel={() => setConfirmingDelete(false)}
            onConfirm={handleDelete}
          />
        </>
      ) : null}
    </AppShell>
  );
}
