"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import toast from "react-hot-toast";

import { DashboardOverview } from "@/components/dashboard/DashboardOverview";
import { AppShell } from "@/components/layout/AppShell";
import { LinkCreateForm } from "@/components/links/LinkCreateForm";
import { LinkTable } from "@/components/links/LinkTable";
import { ApiError } from "@/lib/api";
import { deleteLink, listLinks } from "@/services/links";
import type { LinkOut } from "@/types/api";

export default function DashboardPage() {
  const [links, setLinks] = useState<LinkOut[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);

  const skip = useMemo(() => (page - 1) * pageSize, [page, pageSize]);

  const loadLinks = useCallback(async () => {
    setLoading(true);
    try {
      const response = await listLinks({ skip, limit: pageSize });
      setLinks(response.items);
      setTotal(response.total);
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not load links.");
    } finally {
      setLoading(false);
    }
  }, [pageSize, skip]);

  useEffect(() => {
    void loadLinks();
  }, [loadLinks]);

  const handleCreated = (link: LinkOut) => {
    setPage(1);
    setLinks((current) => [link, ...current.filter((item) => item.short_code !== link.short_code)].slice(0, pageSize));
    setTotal((current) => current + 1);
  };

  const handleDelete = async (code: string) => {
    const previousLinks = links;
    const previousTotal = total;
    setLinks((current) => current.filter((link) => link.short_code !== code));
    setTotal((current) => Math.max(0, current - 1));

    try {
      await deleteLink(code);
    } catch (error) {
      setLinks(previousLinks);
      setTotal(previousTotal);
      toast.error(error instanceof ApiError ? error.message : "Could not delete link.");
      throw error;
    }
  };

  const handlePageSizeChange = (size: number) => {
    setPageSize(size);
    setPage(1);
  };

  return (
    <AppShell title="Dashboard" eyebrow="Workspace">
      <div className="space-y-6">
        <DashboardOverview links={links} total={total} />
        <LinkCreateForm onCreated={handleCreated} />
        <LinkTable
          links={links}
          total={total}
          page={page}
          pageSize={pageSize}
          loading={loading}
          search={search}
          onSearch={setSearch}
          onPageChange={setPage}
          onPageSizeChange={handlePageSizeChange}
          onRefresh={loadLinks}
          onDelete={handleDelete}
        />
      </div>
    </AppShell>
  );
}
