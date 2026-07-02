import { Link2 } from "lucide-react";

import { Skeleton } from "@/components/ui/Skeleton";

export function PageLoader() {
  return (
    <main className="min-h-screen bg-[var(--background)] px-6 py-8 text-[var(--foreground)]">
      <div className="mx-auto flex max-w-6xl items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
          <Link2 className="h-5 w-5" aria-hidden="true" />
        </div>
        <Skeleton className="h-5 w-28" />
      </div>
      <div className="mx-auto mt-12 grid max-w-6xl gap-4 lg:grid-cols-[280px_1fr]">
        <Skeleton className="h-[520px]" />
        <div className="space-y-4">
          <Skeleton className="h-28" />
          <Skeleton className="h-80" />
        </div>
      </div>
    </main>
  );
}
