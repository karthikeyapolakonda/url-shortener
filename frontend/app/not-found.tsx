import Link from "next/link";

import { Brand } from "@/components/layout/Brand";
import { Button } from "@/components/ui/Button";

export default function NotFound() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--background)] px-6 text-[var(--foreground)]">
      <section className="max-w-md text-center">
        <div className="mb-8 flex justify-center">
          <Brand />
        </div>
        <p className="font-mono text-sm font-semibold text-[var(--accent)]">404</p>
        <h1 className="mt-3 text-4xl font-semibold tracking-normal">Page not found</h1>
        <p className="mt-4 text-sm leading-6 text-[var(--muted-foreground)]">
          The page you requested does not exist in the frontend app.
        </p>
        <div className="mt-6 flex justify-center gap-3">
          <Link href="/">
            <Button>Go home</Button>
          </Link>
          <Link href="/dashboard">
            <Button variant="secondary">Dashboard</Button>
          </Link>
        </div>
      </section>
    </main>
  );
}
