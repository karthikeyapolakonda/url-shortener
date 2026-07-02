export const TOKEN_STORAGE_KEY = "stub.access_token";
export const TOKEN_EXPIRES_AT_KEY = "stub.access_token_expires_at";
export const AUTH_COOKIE_NAME = "stub_token";

function isBrowser(): boolean {
  return typeof window !== "undefined";
}

export function getStoredToken(): string | null {
  if (!isBrowser()) return null;
  if (isStoredTokenExpired()) {
    clearStoredToken();
    return null;
  }
  return window.localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function getStoredTokenExpiresAt(): number | null {
  if (!isBrowser()) return null;

  const raw = window.localStorage.getItem(TOKEN_EXPIRES_AT_KEY);
  if (!raw) return null;
  const expiresAt = Number(raw);
  return Number.isFinite(expiresAt) ? expiresAt : null;
}

export function isStoredTokenExpired(bufferMs = 0): boolean {
  const expiresAt = getStoredTokenExpiresAt();
  return expiresAt !== null && Date.now() + bufferMs >= expiresAt;
}

export function setStoredToken(token: string, maxAgeSeconds: number): void {
  if (!isBrowser()) return;

  const expiresAt = Date.now() + maxAgeSeconds * 1000;
  window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  window.localStorage.setItem(TOKEN_EXPIRES_AT_KEY, String(expiresAt));
  const secure = window.location.protocol === "https:" ? "; secure" : "";
  document.cookie = `${AUTH_COOKIE_NAME}=${encodeURIComponent(
    token,
  )}; path=/; max-age=${maxAgeSeconds}; samesite=lax${secure}`;
}

export function clearStoredToken(): void {
  if (!isBrowser()) return;

  window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  window.localStorage.removeItem(TOKEN_EXPIRES_AT_KEY);
  document.cookie = `${AUTH_COOKIE_NAME}=; path=/; max-age=0; samesite=lax`;
}
