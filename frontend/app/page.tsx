"use client";

import Image from "next/image";
import Link from "next/link";
import { motion } from "framer-motion";
import {
  Activity,
  ArrowRight,
  BarChart3,
  CheckCircle2,
  Copy,
  Database,
  Gauge,
  HelpCircle,
  Layers3,
  LockKeyhole,
  Route,
  ServerCog,
  Shield,
  Sparkles,
} from "lucide-react";

import { Brand } from "@/components/layout/Brand";
import { Button } from "@/components/ui/Button";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { API_BASE_URL } from "@/lib/api";

const features = [
  {
    icon: LockKeyhole,
    title: "JWT authentication",
    body: "Register, sign in, persist tokens, auto-login, and recover cleanly from 401 responses.",
  },
  {
    icon: BarChart3,
    title: "Account link analytics",
    body: "Create links, track real click counts, view per-link stats, and delete only your own links.",
  },
  {
    icon: Gauge,
    title: "Production backend signals",
    body: "Health, readiness, liveness, metrics, validation, rate limits, expiration, and redirects are surfaced from the API.",
  },
];

const contractItems = [
  "POST /api/auth/register",
  "POST /api/auth/login",
  "GET /api/auth/me",
  "POST /api/links",
  "GET /api/links?skip&limit",
  "GET /api/links/{code}",
  "DELETE /api/links/{code}",
  "GET /{code}",
];

const architecture = [
  {
    icon: Layers3,
    title: "Next.js App Router",
    body: "Client-first product flows with protected routes, typed services, reusable UI, and Vercel-ready builds.",
  },
  {
    icon: ServerCog,
    title: "FastAPI service",
    body: "The deployed backend owns auth, validation, rate limits, links, redirects, health checks, and metrics.",
  },
  {
    icon: Database,
    title: "Persistent data layer",
    body: "Account-scoped links and click events stay in the backend database, with Redis support for cache and limits.",
  },
  {
    icon: Route,
    title: "Public redirects",
    body: "Short URLs resolve through the backend catch-all route and record clicks before sending users onward.",
  },
];

const pricing = [
  {
    name: "Portfolio",
    price: "$0",
    description: "Show the complete full-stack implementation.",
    features: ["JWT auth", "Custom aliases", "Link expiration", "Click totals"],
  },
  {
    name: "Team",
    price: "$12",
    description: "A realistic product tier for shared link operations.",
    features: ["Account dashboard", "Health checks", "Metrics visibility", "Rate-limit feedback"],
    featured: true,
  },
  {
    name: "Platform",
    price: "Custom",
    description: "For teams that would extend the backend contract.",
    features: ["Audit trails", "Advanced analytics", "SAML-ready path", "Dedicated support"],
  },
];

const faqs = [
  {
    question: "Does the frontend invent any API behavior?",
    answer: "No. Auth, links, health, metrics, and redirects use the deployed backend routes exactly.",
  },
  {
    question: "Is click history shown?",
    answer: "Only aggregate click counts are exposed by the backend today, so the UI does not fake per-click history.",
  },
  {
    question: "How does logout work?",
    answer: "The backend has no logout endpoint, so logout clears the persisted JWT and protected-route cookie locally.",
  },
  {
    question: "Can this deploy to Vercel?",
    answer: "Yes. The app uses Next.js App Router and reads the backend from NEXT_PUBLIC_API_URL.",
  },
];

export default function HomePage() {
  return (
    <main className="min-h-screen overflow-hidden bg-[var(--background)] text-[var(--foreground)]">
      <header className="fixed inset-x-0 top-0 z-40 border-b border-[var(--border)] bg-[var(--background)]/70 px-4 py-3 backdrop-blur-xl sm:px-6">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4">
          <Brand />
          <nav className="flex items-center gap-2">
            <Link
              href="/login"
              className="hidden rounded-lg px-3 py-2 text-sm font-medium text-[var(--muted-foreground)] hover:bg-[var(--surface-hover)] hover:text-[var(--foreground)] sm:inline-flex"
            >
              Login
            </Link>
            <ThemeToggle />
            <Link href="/register">
              <Button size="sm">
                Start
                <ArrowRight className="h-4 w-4" aria-hidden />
              </Button>
            </Link>
          </nav>
        </div>
      </header>

      <section className="relative flex min-h-[88vh] items-center px-4 pb-16 pt-28 sm:px-6">
        <Image
          src="/hero-dashboard.png"
          alt=""
          fill
          priority
          sizes="100vw"
          className="absolute inset-0 object-cover object-center opacity-55"
        />
        <div className="hero-vignette absolute inset-0" />
        <div className="relative mx-auto grid max-w-7xl gap-10 lg:grid-cols-[0.92fr_1.08fr] lg:items-center">
          <motion.div
            initial={{ opacity: 0, y: 18 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.55, ease: "easeOut" }}
            className="max-w-3xl"
          >
            <p className="mb-5 inline-flex items-center gap-2 rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1 text-sm font-medium text-[var(--accent)]">
              <Sparkles className="h-4 w-4" aria-hidden />
              FastAPI backend, Next.js frontend
            </p>
            <h1 className="text-5xl font-semibold leading-[1.02] tracking-normal sm:text-6xl lg:text-7xl">
              Stub
            </h1>
            <p className="mt-5 max-w-2xl text-lg leading-8 text-[var(--muted-foreground)] sm:text-xl">
              Authenticated URL shortening for teams that need custom aliases, expiration,
              account-scoped dashboards, real redirects, and operational confidence.
            </p>
            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <Link href="/register">
                <Button className="w-full sm:w-auto">
                  Create account
                  <ArrowRight className="h-4 w-4" aria-hidden />
                </Button>
              </Link>
              <Link href="/login">
                <Button variant="secondary" className="w-full sm:w-auto">
                  Sign in
                </Button>
              </Link>
            </div>
            <div className="mt-8 grid max-w-xl gap-3 sm:grid-cols-3">
              {["JWT protected", "Custom aliases", "Live redirects"].map((item) => (
                <div key={item} className="flex items-center gap-2 text-sm text-[var(--muted-foreground)]">
                  <CheckCircle2 className="h-4 w-4 text-[var(--success)]" aria-hidden />
                  {item}
                </div>
              ))}
            </div>
          </motion.div>

          <div className="hidden lg:block" aria-hidden="true" />
        </div>
      </section>

      <section className="border-y border-[var(--border)] bg-[var(--surface)] px-4 py-10 backdrop-blur-xl sm:px-6">
        <div className="mx-auto grid max-w-7xl gap-4 md:grid-cols-3">
          {features.map((feature) => (
            <article key={feature.title} className="rounded-lg border border-[var(--border)] bg-[var(--surface-strong)] p-5">
              <div className="mb-4 flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
                <feature.icon className="h-5 w-5" aria-hidden />
              </div>
              <h2 className="text-base font-semibold tracking-normal">{feature.title}</h2>
              <p className="mt-2 text-sm leading-6 text-[var(--muted-foreground)]">{feature.body}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="px-4 py-16 sm:px-6">
        <div className="mx-auto max-w-7xl">
          <div className="max-w-2xl">
            <p className="text-sm font-medium text-[var(--accent)]">Architecture</p>
            <h2 className="mt-3 text-3xl font-semibold tracking-normal sm:text-4xl">
              Clean frontend orchestration over a real backend.
            </h2>
          </div>
          <div className="mt-8 grid gap-4 md:grid-cols-2 lg:grid-cols-4">
            {architecture.map((item) => (
              <article key={item.title} className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
                <div className="mb-4 flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--blue-soft)] text-[var(--blue)]">
                  <item.icon className="h-5 w-5" aria-hidden />
                </div>
                <h3 className="font-semibold tracking-normal">{item.title}</h3>
                <p className="mt-2 text-sm leading-6 text-[var(--muted-foreground)]">{item.body}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="border-y border-[var(--border)] bg-[var(--surface)] px-4 py-16 backdrop-blur-xl sm:px-6">
        <div className="mx-auto grid max-w-7xl gap-8 lg:grid-cols-[0.8fr_1fr] lg:items-start">
          <div>
            <p className="text-sm font-medium text-[var(--accent)]">Backend contract</p>
            <h2 className="mt-3 text-3xl font-semibold tracking-normal sm:text-4xl">
              The frontend follows the deployed API exactly.
            </h2>
            <p className="mt-4 max-w-xl leading-7 text-[var(--muted-foreground)]">
              Requests use <span className="font-mono text-sm">NEXT_PUBLIC_API_URL</span>, currently
              configured for <span className="font-mono text-sm">{API_BASE_URL}</span>. No mock APIs,
              anonymous shortcuts, or invented schemas.
            </p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {contractItems.map((item) => (
              <div key={item} className="flex items-center gap-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-4 py-3">
                <Activity className="h-4 w-4 shrink-0 text-[var(--accent)]" aria-hidden />
                <span className="truncate font-mono text-sm">{item}</span>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="px-4 py-16 sm:px-6">
        <div className="mx-auto max-w-7xl">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
            <div>
              <p className="text-sm font-medium text-[var(--accent)]">Pricing</p>
              <h2 className="mt-3 text-3xl font-semibold tracking-normal sm:text-4xl">
                Product-grade packaging for a portfolio app.
              </h2>
            </div>
            <p className="max-w-md text-sm leading-6 text-[var(--muted-foreground)]">
              Static pricing communicates product thinking while the implementation remains honest about backend capabilities.
            </p>
          </div>
          <div className="mt-8 grid gap-4 lg:grid-cols-3">
            {pricing.map((plan) => (
              <article
                key={plan.name}
                className={
                  plan.featured
                    ? "rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] p-6 shadow-lg"
                    : "rounded-lg border border-[var(--border)] bg-[var(--surface)] p-6"
                }
              >
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h3 className="text-lg font-semibold tracking-normal">{plan.name}</h3>
                    <p className="mt-1 text-sm leading-6 text-[var(--muted-foreground)]">{plan.description}</p>
                  </div>
                  {plan.featured ? (
                    <span className="rounded-full bg-[var(--accent)] px-2.5 py-1 text-xs font-medium text-white">
                      Popular
                    </span>
                  ) : null}
                </div>
                <p className="mt-6 text-4xl font-semibold tracking-normal">
                  {plan.price}
                  {plan.price.startsWith("$") ? (
                    <span className="text-sm font-normal text-[var(--muted-foreground)]"> /mo</span>
                  ) : null}
                </p>
                <ul className="mt-6 space-y-3">
                  {plan.features.map((feature) => (
                    <li key={feature} className="flex items-center gap-2 text-sm">
                      <CheckCircle2 className="h-4 w-4 text-[var(--success)]" aria-hidden />
                      {feature}
                    </li>
                  ))}
                </ul>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="px-4 pb-16 sm:px-6">
        <div className="mx-auto grid max-w-7xl gap-4 md:grid-cols-3">
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
            <Copy className="mb-4 h-5 w-5 text-[var(--blue)]" aria-hidden />
            <h3 className="font-semibold">Copy-ready short links</h3>
            <p className="mt-2 text-sm leading-6 text-[var(--muted-foreground)]">
              One-click clipboard support for every returned <span className="font-mono">short_url</span>.
            </p>
          </div>
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
            <Shield className="mb-4 h-5 w-5 text-[var(--success)]" aria-hidden />
            <h3 className="font-semibold">Protected routes</h3>
            <p className="mt-2 text-sm leading-6 text-[var(--muted-foreground)]">
              Middleware and browser-side guards keep private pages behind authentication.
            </p>
          </div>
          <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-5">
            <Gauge className="mb-4 h-5 w-5 text-[var(--coral)]" aria-hidden />
            <h3 className="font-semibold">Ops-aware UI</h3>
            <p className="mt-2 text-sm leading-6 text-[var(--muted-foreground)]">
              Settings surface backend health, readiness, liveness, metrics availability, and API configuration.
            </p>
          </div>
        </div>
      </section>

      <section className="px-4 pb-20 sm:px-6">
        <div className="mx-auto max-w-4xl">
          <div className="mb-8 flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
              <HelpCircle className="h-5 w-5" aria-hidden />
            </div>
            <div>
              <p className="text-sm font-medium text-[var(--accent)]">FAQ</p>
              <h2 className="text-2xl font-semibold tracking-normal">Straight answers for reviewers.</h2>
            </div>
          </div>
          <div className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)] bg-[var(--surface)]">
            {faqs.map((item) => (
              <details key={item.question} className="group p-5">
                <summary className="cursor-pointer list-none font-medium">
                  <span className="inline-flex w-full items-center justify-between gap-4">
                    {item.question}
                    <ArrowRight className="h-4 w-4 shrink-0 text-[var(--muted-foreground)] transition group-open:rotate-90" aria-hidden />
                  </span>
                </summary>
                <p className="mt-3 text-sm leading-6 text-[var(--muted-foreground)]">{item.answer}</p>
              </details>
            ))}
          </div>
        </div>
      </section>
    </main>
  );
}
