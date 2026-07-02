"use client";

import { RotateCcw } from "lucide-react";

import { Brand } from "@/components/layout/Brand";
import { Button } from "@/components/ui/Button";

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--background)] px-6 text-[var(--foreground)]">
      <section className="max-w-lg text-center">
        <div className="mb-8 flex justify-center">
          <Brand />
        </div>
        <p className="font-mono text-sm font-semibold text-[var(--danger)]">500</p>
        <h1 className="mt-3 text-4xl font-semibold tracking-normal">Something went wrong</h1>
        <p className="mt-4 text-sm leading-6 text-[var(--muted-foreground)]">
          {error.message || "The frontend hit an unexpected error."}
        </p>
        <Button className="mt-6" onClick={reset}>
          <RotateCcw className="h-4 w-4" aria-hidden />
          Retry
        </Button>
      </section>
    </main>
  );
}
