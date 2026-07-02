"use client";

import { useEffect } from "react";
import { usePathname, useRouter } from "next/navigation";

import { useAuth } from "@/contexts/AuthContext";
import { PageLoader } from "@/components/ui/PageLoader";

export function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { user, initializing } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (!initializing && !user) {
      router.replace(`/login?next=${encodeURIComponent(pathname)}`);
    }
  }, [initializing, pathname, router, user]);

  if (initializing || !user) return <PageLoader />;

  return <>{children}</>;
}
