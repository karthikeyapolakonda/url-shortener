"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BarChart3,
  Home,
  LogOut,
  Menu,
  Settings,
  ShieldCheck,
  User,
  X,
  type LucideIcon,
} from "lucide-react";
import { useState } from "react";

import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { Brand } from "@/components/layout/Brand";
import { Button } from "@/components/ui/Button";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { useAuth } from "@/contexts/AuthContext";
import { cn } from "@/utils/cn";

const navItems = [
  { href: "/dashboard", label: "Dashboard", icon: Home },
  { href: "/profile", label: "Profile", icon: User },
  { href: "/settings", label: "Settings", icon: Settings },
];

function NavLink({
  href,
  label,
  icon: Icon,
  onClick,
}: {
  href: string;
  label: string;
  icon: LucideIcon;
  onClick?: () => void;
}) {
  const pathname = usePathname();
  const active = pathname === href || pathname.startsWith(`${href}/`);

  return (
    <Link
      href={href}
      onClick={onClick}
      className={cn(
        "flex h-10 items-center gap-3 rounded-lg px-3 text-sm font-medium transition",
        active
          ? "bg-[var(--accent-soft)] text-[var(--accent)]"
          : "text-[var(--muted-foreground)] hover:bg-[var(--surface-hover)] hover:text-[var(--foreground)]",
      )}
    >
      <Icon className="h-4 w-4" aria-hidden />
      {label}
    </Link>
  );
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { user, logout } = useAuth();

  return (
    <aside className="flex h-full flex-col">
      <div className="mb-8 flex items-center justify-between">
        <Brand />
        <div className="lg:hidden">
          <ThemeToggle />
        </div>
      </div>

      <nav className="space-y-1">
        {navItems.map((item) => (
          <NavLink key={item.href} {...item} onClick={onNavigate} />
        ))}
      </nav>

      <div className="mt-8 rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
        <div className="mb-3 flex h-9 w-9 items-center justify-center rounded-lg bg-[var(--success-soft)] text-[var(--success)]">
          <ShieldCheck className="h-4 w-4" aria-hidden />
        </div>
        <p className="text-sm font-medium text-[var(--foreground)]">JWT protected</p>
        <p className="mt-1 text-xs leading-5 text-[var(--muted-foreground)]">
          Every link request is scoped to your account by the backend.
        </p>
      </div>

      <div className="mt-auto border-t border-[var(--border)] pt-4">
        <div className="mb-3 min-w-0">
          <p className="truncate text-sm font-medium">{user?.email}</p>
          <p className="text-xs text-[var(--muted-foreground)]">Active account</p>
        </div>
        <Button variant="ghost" className="w-full justify-start" onClick={() => logout()}>
          <LogOut className="h-4 w-4" aria-hidden />
          Log out
        </Button>
      </div>
    </aside>
  );
}

export function AppShell({ children, title, eyebrow }: { children: React.ReactNode; title: string; eyebrow?: string }) {
  const [mobileOpen, setMobileOpen] = useState(false);

  return (
    <ProtectedRoute>
      <div className="min-h-screen bg-[var(--background)] text-[var(--foreground)]">
        <div className="fixed inset-y-0 left-0 hidden w-72 border-r border-[var(--border)] bg-[var(--surface-strong)] p-5 backdrop-blur-xl lg:block">
          <Sidebar />
        </div>

        {mobileOpen ? (
          <div className="fixed inset-0 z-50 lg:hidden">
            <button
              type="button"
              className="absolute inset-0 bg-black/40"
              aria-label="Close navigation"
              onClick={() => setMobileOpen(false)}
            />
            <div className="absolute inset-y-0 left-0 w-[min(20rem,85vw)] border-r border-[var(--border)] bg-[var(--surface-strong)] p-5 shadow-2xl backdrop-blur-xl">
              <div className="mb-4 flex justify-end">
                <Button variant="ghost" size="icon" onClick={() => setMobileOpen(false)} aria-label="Close navigation">
                  <X className="h-4 w-4" aria-hidden />
                </Button>
              </div>
              <Sidebar onNavigate={() => setMobileOpen(false)} />
            </div>
          </div>
        ) : null}

        <div className="lg:pl-72">
          <header className="sticky top-0 z-30 border-b border-[var(--border)] bg-[var(--background)]/82 px-4 py-3 backdrop-blur-xl sm:px-6">
            <div className="mx-auto flex max-w-7xl items-center justify-between gap-4">
              <div className="flex min-w-0 items-center gap-3">
                <Button
                  variant="secondary"
                  size="icon"
                  className="lg:hidden"
                  onClick={() => setMobileOpen(true)}
                  aria-label="Open navigation"
                >
                  <Menu className="h-4 w-4" aria-hidden />
                </Button>
                <div className="min-w-0">
                  {eyebrow ? (
                    <p className="text-xs font-medium uppercase text-[var(--muted-foreground)]">{eyebrow}</p>
                  ) : null}
                  <h1 className="truncate text-lg font-semibold tracking-normal sm:text-xl">{title}</h1>
                </div>
              </div>
              <div className="hidden items-center gap-2 lg:flex">
                <Link
                  href="/dashboard#links"
                  className="inline-flex h-9 items-center gap-2 rounded-lg px-3 text-sm font-medium text-[var(--muted-foreground)] hover:bg-[var(--surface-hover)] hover:text-[var(--foreground)]"
                >
                  <BarChart3 className="h-4 w-4" aria-hidden />
                  Links
                </Link>
                <ThemeToggle />
              </div>
            </div>
          </header>

          <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6 sm:py-8">{children}</main>
        </div>
      </div>
    </ProtectedRoute>
  );
}
