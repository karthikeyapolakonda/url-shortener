"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import { ArrowDownAZ, ArrowUpAZ, Check, Copy, ExternalLink, RefreshCw, Search, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import toast from "react-hot-toast";

import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Pagination } from "@/components/ui/Pagination";
import { Skeleton } from "@/components/ui/Skeleton";
import { expiryLabel, formatDateTime, formatNumber, isExpired, shortUrlDisplay, truncateUrl } from "@/lib/format";
import type { LinkOut } from "@/types/api";

type SortKey = "created_at" | "clicks" | "short_code" | "expires_at";
type SortDirection = "asc" | "desc";
type StatusFilter = "all" | "active" | "expired" | "inactive";

const pageSizes = [10, 20, 50];

export function LinkTable({
  links,
  total,
  page,
  pageSize,
  loading,
  search,
  onSearch,
  onPageChange,
  onPageSizeChange,
  onRefresh,
  onDelete,
}: {
  links: LinkOut[];
  total: number;
  page: number;
  pageSize: number;
  loading: boolean;
  search: string;
  onSearch: (value: string) => void;
  onPageChange: (page: number) => void;
  onPageSizeChange: (size: number) => void;
  onRefresh: () => void;
  onDelete: (code: string) => Promise<void>;
}) {
  const [sortKey, setSortKey] = useState<SortKey>("created_at");
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [copiedCode, setCopiedCode] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<LinkOut | null>(null);

  const visibleLinks = useMemo(() => {
    const query = search.trim().toLowerCase();
    const filtered = links.filter((linkItem) => {
      const expired = isExpired(linkItem.expires_at);
      const matchesStatus =
        statusFilter === "all" ||
        (statusFilter === "active" && linkItem.is_active && !expired) ||
        (statusFilter === "expired" && expired) ||
        (statusFilter === "inactive" && !linkItem.is_active);
      const matchesQuery = query
        ? [linkItem.short_code, linkItem.short_url, linkItem.original_url]
            .join(" ")
            .toLowerCase()
            .includes(query)
        : true;
      return matchesStatus && matchesQuery;
    });

    return [...filtered].sort((a, b) => {
      const modifier = sortDirection === "asc" ? 1 : -1;
      if (sortKey === "clicks") return (a.clicks - b.clicks) * modifier;
      const aValue = a[sortKey] ?? "";
      const bValue = b[sortKey] ?? "";
      return String(aValue).localeCompare(String(bValue)) * modifier;
    });
  }, [links, search, sortDirection, sortKey, statusFilter]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDirection((direction) => (direction === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(key);
    setSortDirection(key === "short_code" ? "asc" : "desc");
  };

  const copyLink = async (linkItem: LinkOut) => {
    try {
      await navigator.clipboard.writeText(linkItem.short_url);
      setCopiedCode(linkItem.short_code);
      window.setTimeout(() => {
        setCopiedCode((current) => (current === linkItem.short_code ? null : current));
      }, 1600);
      toast.success("Short link copied.");
    } catch {
      toast.error("Clipboard unavailable in this browser.");
    }
  };

  const requestDelete = (linkItem: LinkOut) => {
    setPendingDelete(linkItem);
  };

  const confirmDelete = async () => {
    if (!pendingDelete) return;
    const code = pendingDelete.short_code;
    setDeleting(code);
    try {
      await onDelete(code);
      toast.success("Link deleted.");
      setPendingDelete(null);
    } finally {
      setDeleting(null);
    }
  };

  const SortIcon = sortDirection === "asc" ? ArrowDownAZ : ArrowUpAZ;

  return (
    <section id="links" className="overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--surface)] backdrop-blur-xl">
      <div className="flex flex-col gap-3 border-b border-[var(--border)] p-4 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <h2 className="text-lg font-semibold tracking-normal">Links</h2>
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">
            Backend pagination with client-side search and sorting for the current page.
          </p>
        </div>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          <label className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--muted-foreground)]" />
            <input
              value={search}
              onChange={(event) => onSearch(event.target.value)}
              placeholder="Search links"
              className="h-10 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] pl-9 pr-3 text-sm outline-none focus:border-[var(--accent)] focus:ring-4 focus:ring-[var(--accent-ring)] sm:w-64"
            />
          </label>
          <select
            value={pageSize}
            onChange={(event) => onPageSizeChange(Number(event.target.value))}
            className="h-10 rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] px-3 text-sm outline-none focus:border-[var(--accent)] focus:ring-4 focus:ring-[var(--accent-ring)]"
          >
            {pageSizes.map((size) => (
              <option key={size} value={size}>
                {size} / page
              </option>
            ))}
          </select>
          <select
            value={statusFilter}
            onChange={(event) => setStatusFilter(event.target.value as StatusFilter)}
            className="h-10 rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] px-3 text-sm outline-none focus:border-[var(--accent)] focus:ring-4 focus:ring-[var(--accent-ring)]"
            aria-label="Filter links by status"
          >
            <option value="all">All statuses</option>
            <option value="active">Active</option>
            <option value="expired">Expired</option>
            <option value="inactive">Inactive</option>
          </select>
          <Button variant="secondary" size="icon" onClick={onRefresh} disabled={loading} aria-label="Refresh links">
            <RefreshCw className={loading ? "h-4 w-4 animate-spin" : "h-4 w-4"} aria-hidden />
          </Button>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-[var(--border)]">
          <thead>
            <tr className="text-left text-xs font-medium uppercase text-[var(--muted-foreground)]">
              <th className="px-4 py-3">
                <button type="button" onClick={() => toggleSort("short_code")} className="inline-flex items-center gap-1">
                  Code {sortKey === "short_code" ? <SortIcon className="h-3.5 w-3.5" aria-hidden /> : null}
                </button>
              </th>
              <th className="px-4 py-3">Destination</th>
              <th className="px-4 py-3">
                <button type="button" onClick={() => toggleSort("clicks")} className="inline-flex items-center gap-1">
                  Clicks {sortKey === "clicks" ? <SortIcon className="h-3.5 w-3.5" aria-hidden /> : null}
                </button>
              </th>
              <th className="px-4 py-3">
                <button type="button" onClick={() => toggleSort("created_at")} className="inline-flex items-center gap-1">
                  Created {sortKey === "created_at" ? <SortIcon className="h-3.5 w-3.5" aria-hidden /> : null}
                </button>
              </th>
              <th className="px-4 py-3">
                <button type="button" onClick={() => toggleSort("expires_at")} className="inline-flex items-center gap-1">
                  Expiration {sortKey === "expires_at" ? <SortIcon className="h-3.5 w-3.5" aria-hidden /> : null}
                </button>
              </th>
              <th className="px-4 py-3 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border)]">
            {loading ? (
              Array.from({ length: 5 }).map((_, index) => (
                <tr key={index}>
                  <td className="px-4 py-4"><Skeleton className="h-5 w-24" /></td>
                  <td className="px-4 py-4"><Skeleton className="h-5 w-64" /></td>
                  <td className="px-4 py-4"><Skeleton className="h-5 w-12" /></td>
                  <td className="px-4 py-4"><Skeleton className="h-5 w-28" /></td>
                  <td className="px-4 py-4"><Skeleton className="h-5 w-28" /></td>
                  <td className="px-4 py-4"><Skeleton className="ml-auto h-8 w-28" /></td>
                </tr>
              ))
            ) : visibleLinks.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-4 py-12 text-center">
                  <p className="font-medium">No links found</p>
                  <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                    Create a link, clear your search, or change filters.
                  </p>
                </td>
              </tr>
            ) : (
              visibleLinks.map((linkItem) => {
                const expired = isExpired(linkItem.expires_at);
                return (
                  <tr key={linkItem.short_code} className="align-middle">
                    <td className="whitespace-nowrap px-4 py-4">
                      <Link href={`/stats/${encodeURIComponent(linkItem.short_code)}`} className="font-mono text-sm font-semibold text-[var(--accent)] hover:underline">
                        {linkItem.short_code}
                      </Link>
                    </td>
                    <td className="min-w-[260px] px-4 py-4">
                      <div className="max-w-md">
                        <p className="truncate text-sm font-medium" title={linkItem.original_url}>
                          {truncateUrl(shortUrlDisplay(linkItem.original_url), 58)}
                        </p>
                        <a
                          href={linkItem.short_url}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-1 inline-flex max-w-full items-center gap-1 truncate text-xs text-[var(--muted-foreground)] hover:text-[var(--accent)]"
                        >
                          {shortUrlDisplay(linkItem.short_url)}
                          <ExternalLink className="h-3 w-3 shrink-0" aria-hidden />
                        </a>
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-4 text-sm">{formatNumber(linkItem.clicks)}</td>
                    <td className="whitespace-nowrap px-4 py-4 text-sm text-[var(--muted-foreground)]">
                      {formatDateTime(linkItem.created_at)}
                    </td>
                    <td className="whitespace-nowrap px-4 py-4">
                      <Badge tone={expired ? "danger" : linkItem.expires_at ? "warning" : "success"}>
                        {expiryLabel(linkItem.expires_at)}
                      </Badge>
                    </td>
                    <td className="whitespace-nowrap px-4 py-4 text-right">
                      <div className="inline-flex items-center gap-2">
                        <Button
                          variant={copiedCode === linkItem.short_code ? "primary" : "secondary"}
                          size="icon"
                          onClick={() => copyLink(linkItem)}
                          aria-label={`Copy ${linkItem.short_code}`}
                        >
                          <motion.span
                            key={copiedCode === linkItem.short_code ? "copied" : "copy"}
                            initial={{ scale: 0.82, opacity: 0 }}
                            animate={{ scale: 1, opacity: 1 }}
                            transition={{ duration: 0.16 }}
                          >
                            {copiedCode === linkItem.short_code ? (
                              <Check className="h-4 w-4" aria-hidden />
                            ) : (
                              <Copy className="h-4 w-4" aria-hidden />
                            )}
                          </motion.span>
                        </Button>
                        <Button
                          variant="danger"
                          size="icon"
                          onClick={() => requestDelete(linkItem)}
                          loading={deleting === linkItem.short_code}
                          aria-label={`Delete ${linkItem.short_code}`}
                        >
                          <Trash2 className="h-4 w-4" aria-hidden />
                        </Button>
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {!loading && visibleLinks.length > 0 ? (
        <div className="border-t border-[var(--border)] px-4 py-2 text-xs text-[var(--muted-foreground)]">
          Showing {formatNumber(visibleLinks.length)} filtered item{visibleLinks.length === 1 ? "" : "s"} from this loaded page.
        </div>
      ) : null}

      <Pagination page={page} pageSize={pageSize} total={total} onPageChange={onPageChange} />

      <ConfirmDialog
        open={Boolean(pendingDelete)}
        title="Delete short link?"
        description={
          pendingDelete
            ? `This will permanently delete ${pendingDelete.short_code}. Existing short URLs for this code will stop resolving.`
            : ""
        }
        confirmLabel="Delete link"
        loading={Boolean(deleting)}
        onCancel={() => setPendingDelete(null)}
        onConfirm={confirmDelete}
      />
    </section>
  );
}
