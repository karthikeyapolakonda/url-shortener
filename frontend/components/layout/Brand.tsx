import Link from "next/link";
import { Link2 } from "lucide-react";

import { cn } from "@/utils/cn";

export function Brand({ compact = false, className }: { compact?: boolean; className?: string }) {
  return (
    <Link href="/" className={cn("inline-flex items-center gap-2", className)}>
      <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-[var(--accent)] text-white shadow-sm">
        <Link2 className="h-4 w-4" aria-hidden="true" />
      </span>
      {!compact ? (
        <span className="text-base font-semibold tracking-normal text-[var(--foreground)]">Stub</span>
      ) : null}
    </Link>
  );
}
