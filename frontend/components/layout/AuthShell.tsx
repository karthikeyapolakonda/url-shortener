import Link from "next/link";

import { Brand } from "@/components/layout/Brand";
import { ThemeToggle } from "@/components/ui/ThemeToggle";

export function AuthShell({
  children,
  title,
  subtitle,
  footer,
}: {
  children: React.ReactNode;
  title: string;
  subtitle: string;
  footer: React.ReactNode;
}) {
  return (
    <main className="min-h-screen overflow-hidden bg-[var(--background)] px-5 py-6 text-[var(--foreground)]">
      <div className="mx-auto flex max-w-6xl items-center justify-between">
        <Brand />
        <div className="flex items-center gap-2">
          <Link
            href="/"
            className="rounded-lg px-3 py-2 text-sm font-medium text-[var(--muted-foreground)] hover:bg-[var(--surface-hover)] hover:text-[var(--foreground)]"
          >
            Home
          </Link>
          <ThemeToggle />
        </div>
      </div>

      <section className="mx-auto grid max-w-6xl gap-10 py-14 lg:grid-cols-[1fr_440px] lg:items-center lg:py-20">
        <div className="max-w-2xl">
          <p className="mb-4 inline-flex rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1 text-sm font-medium text-[var(--accent)]">
            Authenticated link operations
          </p>
          <h1 className="text-4xl font-semibold leading-tight tracking-normal sm:text-5xl">
            Secure short links with a real production backend.
          </h1>
          <p className="mt-5 max-w-xl text-base leading-7 text-[var(--muted-foreground)]">
            JWT sessions, account-scoped links, custom aliases, expiration, rate limits, and
            backend health visibility all flow through the deployed FastAPI API.
          </p>
        </div>

        <div className="glass-panel rounded-lg p-6">
          <div className="mb-6">
            <h2 className="text-2xl font-semibold tracking-normal">{title}</h2>
            <p className="mt-2 text-sm leading-6 text-[var(--muted-foreground)]">{subtitle}</p>
          </div>
          {children}
          <div className="mt-6 border-t border-[var(--border)] pt-5 text-center text-sm text-[var(--muted-foreground)]">
            {footer}
          </div>
        </div>
      </section>
    </main>
  );
}
