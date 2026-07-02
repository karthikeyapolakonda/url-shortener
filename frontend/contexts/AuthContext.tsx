"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import toast from "react-hot-toast";

import {
  clearStoredToken,
  getStoredToken,
  getStoredTokenExpiresAt,
  isStoredTokenExpired,
  setStoredToken,
} from "@/lib/storage";
import { getCurrentUser, loginUser, registerUser } from "@/services/auth";
import type { TokenResponse, User } from "@/types/api";

interface AuthContextValue {
  user: User | null;
  token: string | null;
  tokenExpiresAt: number | null;
  initializing: boolean;
  login: (payload: { email: string; password: string }) => Promise<void>;
  register: (payload: { email: string; password: string }) => Promise<void>;
  logout: (options?: { redirect?: boolean; silent?: boolean }) => void;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

function persistSession(response: TokenResponse): void {
  setStoredToken(response.access_token, response.expires_in);
}

function nextDestination(): string {
  if (typeof window === "undefined") return "/dashboard";
  const next = new URLSearchParams(window.location.search).get("next");
  return next && next.startsWith("/") ? next : "/dashboard";
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [user, setUser] = useState<User | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [tokenExpiresAt, setTokenExpiresAt] = useState<number | null>(null);
  const [initializing, setInitializing] = useState(true);

  const logout = useCallback(
    (options: { redirect?: boolean; silent?: boolean } = {}) => {
      clearStoredToken();
      setToken(null);
      setTokenExpiresAt(null);
      setUser(null);
      if (!options.silent) toast.success("Signed out.");
      if (options.redirect !== false) router.replace("/login");
    },
    [router],
  );

  const refreshUser = useCallback(async () => {
    if (isStoredTokenExpired()) {
      logout({ silent: true });
      return;
    }
    const currentUser = await getCurrentUser();
    setUser(currentUser);
  }, [logout]);

  useEffect(() => {
    let active = true;
    const storedToken = getStoredToken();

    if (!storedToken) {
      setInitializing(false);
      return;
    }

    setToken(storedToken);
    setTokenExpiresAt(getStoredTokenExpiresAt());
    getCurrentUser()
      .then((currentUser) => {
        if (!active) return;
        setUser(currentUser);
      })
      .catch(() => {
        if (!active) return;
        clearStoredToken();
        setToken(null);
        setTokenExpiresAt(null);
        setUser(null);
      })
      .finally(() => {
        if (active) setInitializing(false);
      });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const handleUnauthorized = () => {
      setToken(null);
      setTokenExpiresAt(null);
      setUser(null);
      if (!pathname.startsWith("/login") && !pathname.startsWith("/register")) {
        toast.error("Your session expired. Please sign in again.");
        router.replace(`/login?next=${encodeURIComponent(pathname)}`);
      }
    };

    window.addEventListener("auth:unauthorized", handleUnauthorized);
    return () => window.removeEventListener("auth:unauthorized", handleUnauthorized);
  }, [pathname, router]);

  useEffect(() => {
    if (!token) return undefined;

    const refreshIfNeeded = () => {
      if (isStoredTokenExpired()) {
        logout({ silent: true });
        return;
      }

      void getCurrentUser()
        .then((currentUser) => setUser(currentUser))
        .catch(() => {
          clearStoredToken();
          setToken(null);
          setTokenExpiresAt(null);
          setUser(null);
        });
    };

    const handleFocus = () => refreshIfNeeded();
    const handleVisibility = () => {
      if (document.visibilityState === "visible") refreshIfNeeded();
    };

    window.addEventListener("focus", handleFocus);
    document.addEventListener("visibilitychange", handleVisibility);
    const intervalId = window.setInterval(refreshIfNeeded, 5 * 60 * 1000);

    return () => {
      window.removeEventListener("focus", handleFocus);
      document.removeEventListener("visibilitychange", handleVisibility);
      window.clearInterval(intervalId);
    };
  }, [logout, token]);

const login = useCallback(
  async (payload: { email: string; password: string }) => {
    console.log("1. Login started");

    const response = await loginUser(payload);
    console.log("2. Login API success", response);

    persistSession(response);
    console.log("3. Token stored");

    setToken(response.access_token);
    setTokenExpiresAt(getStoredTokenExpiresAt());
    setUser(response.user);

    console.log("4. Redirecting...");
    router.push("/dashboard");
  },
  [router],
);

  const register = useCallback(
    async (payload: { email: string; password: string }) => {
      const response = await registerUser(payload);
      persistSession(response);
      setToken(response.access_token);
      setTokenExpiresAt(getStoredTokenExpiresAt());
      setUser(response.user);
      toast.success("Account created.");
      router.replace("/dashboard");
    },
    [router],
  );

  const value = useMemo(
    () => ({
      user,
      token,
      tokenExpiresAt,
      initializing,
      login,
      register,
      logout,
      refreshUser,
    }),
    [user, token, tokenExpiresAt, initializing, login, register, logout, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return context;
}
