"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { formatNumber } from "@/lib/format";

export function Pagination({
  page,
  pageSize,
  total,
  onPageChange,
}: {
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (page: number) => void;
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(page * pageSize, total);
  const pages = Array.from({ length: totalPages }, (_, index) => index + 1).filter(
    (candidate) =>
      candidate === 1 ||
      candidate === totalPages ||
      Math.abs(candidate - page) <= 1,
  );

  return (
    <div className="flex flex-col gap-3 border-t border-[var(--border)] px-4 py-4 sm:flex-row sm:items-center sm:justify-between">
      <p className="text-sm text-[var(--muted-foreground)]">
        {formatNumber(from)}-{formatNumber(to)} of {formatNumber(total)}
      </p>
      <div className="flex items-center gap-2">
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => onPageChange(page - 1)}
          disabled={page <= 1}
        >
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />
          Previous
        </Button>
        <div className="hidden items-center gap-1 sm:flex" aria-label="Pagination pages">
          {pages.map((candidate, index) => {
            const previous = pages[index - 1];
            const needsGap = previous !== undefined && candidate - previous > 1;
            return (
              <span key={candidate} className="inline-flex items-center gap-1">
                {needsGap ? (
                  <span className="px-1 text-sm text-[var(--muted-foreground)]">...</span>
                ) : null}
                <Button
                  type="button"
                  variant={candidate === page ? "primary" : "secondary"}
                  size="icon"
                  onClick={() => onPageChange(candidate)}
                  aria-current={candidate === page ? "page" : undefined}
                >
                  {candidate}
                </Button>
              </span>
            );
          })}
        </div>
        <span className="min-w-16 text-center text-sm text-[var(--muted-foreground)] sm:hidden">
          {page} / {totalPages}
        </span>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => onPageChange(page + 1)}
          disabled={page >= totalPages}
        >
          Next
          <ChevronRight className="h-4 w-4" aria-hidden="true" />
        </Button>
      </div>
    </div>
  );
}
