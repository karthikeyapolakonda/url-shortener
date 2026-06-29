"use client";

import { useCallback, useEffect, useState } from "react";
import { ApiError, deleteLink, fetchLinkStats, shortenUrl, type LinkOut } from "@/lib/api";
import { relativeTime, shortUrlDisplay, truncateUrl } from "@/lib/format";

const STORAGE_KEY = "stub.codes";
const MAX_HISTORY = 25;

function readStoredCodes(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as string[]) : [];
  } catch {
    return [];
  }
}

function writeStoredCodes(codes: string[]) {
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(codes.slice(0, MAX_HISTORY)));
}

function TicketIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" className="text-text-muted">
      <rect x="1" y="3" width="14" height="10" rx="2" stroke="currentColor" strokeWidth="1.2" />
      <circle cx="1" cy="8" r="1.4" fill="#191816" stroke="currentColor" strokeWidth="1" />
      <circle cx="15" cy="8" r="1.4" fill="#191816" stroke="currentColor" strokeWidth="1" />
    </svg>
  );
}

export default function Home() {
  const [url, setUrl] = useState("");
  const [customCode, setCustomCode] = useState("");
  const [expiresInDays, setExpiresInDays] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<LinkOut | null>(null);
  const [history, setHistory] = useState<LinkOut[]>([]);
  const [copiedCode, setCopiedCode] = useState<string | null>(null);

  // Hydrate history from whichever codes this browser has issued before.
  useEffect(() => {
    const codes = readStoredCodes();
    if (codes.length === 0) return;

    Promise.allSettled(codes.map((code) => fetchLinkStats(code))).then((results) => {
      const found: LinkOut[] = [];
      const survivingCodes: string[] = [];
      results.forEach((r, i) => {
        if (r.status === "fulfilled") {
          found.push(r.value);
          survivingCodes.push(codes[i]);
        }
      });
      setHistory(found);
      writeStoredCodes(survivingCodes);
    });
  }, []);

  const handleCopy = useCallback(async (text: string, code: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedCode(code);
      setTimeout(() => setCopiedCode((c) => (c === code ? null : c)), 1500);
    } catch {
      // Clipboard API unavailable (e.g. insecure context) — fail quietly.
    }
  }, []);

  const handleVoid = useCallback(async (code: string) => {
    setHistory((h) => h.filter((l) => l.short_code !== code));
    writeStoredCodes(readStoredCodes().filter((c) => c !== code));
    if (result?.short_code === code) setResult(null);
    try {
      await deleteLink(code);
    } catch {
      // Already removed from the UI; a failed network call here isn't worth surfacing.
    }
  }, [result]);

  const handleSubmit = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      setError(null);

      if (!url.trim()) {
        setError("Paste a link first.");
        return;
      }

      setLoading(true);
      try {
        const link = await shortenUrl({
          url: url.trim(),
          customCode: customCode.trim() || undefined,
          expiresInDays: expiresInDays ? Number(expiresInDays) : undefined,
        });
        setResult(link);
        setHistory((h) => [link, ...h.filter((l) => l.short_code !== link.short_code)]);
        writeStoredCodes([link.short_code, ...readStoredCodes().filter((c) => c !== link.short_code)]);
        setUrl("");
        setCustomCode("");
        setExpiresInDays("");
      } catch (err) {
        if (err instanceof ApiError) {
          setError(err.message);
        } else {
          setError("Something went wrong issuing that ticket. Try again.");
        }
      } finally {
        setLoading(false);
      }
    },
    [url, customCode, expiresInDays],
  );

  return (
    <main className="min-h-screen px-6 py-16 sm:py-24">
      <div className="mx-auto w-full max-w-xl">
        <div className="mb-12 flex items-center gap-2">
          <TicketIcon />
          <span className="font-mono text-sm tracking-wide text-text-muted">stub.</span>
        </div>

        <h1 className="mb-2 font-mono text-3xl font-semibold leading-tight text-text-bright sm:text-4xl">
          Paste a long link.
          <br />
          Get a short ticket back.
        </h1>
        <p className="mb-10 text-text-muted">
          No account needed. Tickets are free, and yours to void anytime.
        </p>

        <form onSubmit={handleSubmit} className="mb-2 space-y-3">
          <input
            type="text"
            inputMode="url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://example.com/your-really-long-link"
            className="w-full rounded-lg border border-line bg-paper-deep px-4 py-3.5 font-mono text-sm text-text-bright placeholder:text-text-muted/60"
          />

          {showAdvanced && (
            <div className="flex flex-col gap-3 sm:flex-row">
              <input
                type="text"
                value={customCode}
                onChange={(e) => setCustomCode(e.target.value)}
                placeholder="custom-code (optional)"
                className="flex-1 rounded-lg border border-line bg-paper-deep px-4 py-2.5 font-mono text-sm text-text-bright placeholder:text-text-muted/60"
              />
              <select
                value={expiresInDays}
                onChange={(e) => setExpiresInDays(e.target.value)}
                className="rounded-lg border border-line bg-paper-deep px-4 py-2.5 text-sm text-text-bright"
              >
                <option value="">Never expires</option>
                <option value="7">Expires in 7 days</option>
                <option value="30">Expires in 30 days</option>
                <option value="90">Expires in 90 days</option>
                <option value="365">Expires in 1 year</option>
              </select>
            </div>
          )}

          <div className="flex items-center justify-between pt-1">
            <button
              type="button"
              onClick={() => setShowAdvanced((s) => !s)}
              className="text-xs text-text-muted hover:text-text-bright"
            >
              {showAdvanced ? "Hide options" : "Customize"}
            </button>
            <button
              type="submit"
              disabled={loading}
              className="rounded-lg bg-stamp px-5 py-2.5 text-sm font-medium text-paper transition-colors hover:bg-stamp-bright disabled:opacity-50"
            >
              {loading ? "Issuing…" : "Issue ticket"}
            </button>
          </div>
        </form>

        {error && <p className="mb-6 text-sm text-ember">{error}</p>}

        {result && (
          <div className="ticket-enter relative mb-10 mt-8 flex overflow-hidden rounded-xl bg-paper shadow-lg">
            <div className="min-w-0 flex-1 p-5">
              <p className="mb-1 font-mono text-[11px] uppercase tracking-wider text-text-ink/50">
                Original
              </p>
              <p className="truncate font-mono text-sm text-text-ink" title={result.original_url}>
                {shortUrlDisplay(result.original_url)}
              </p>
              <p className="mt-3 text-xs text-text-ink/50">issued {relativeTime(result.created_at)}</p>
            </div>

            <div className="ticket-perforation">
              <span className="ticket-notch ticket-notch-top" />
              <span className="ticket-notch ticket-notch-bottom" />
            </div>

            <div className="flex min-w-0 flex-1 flex-col items-start justify-center p-5">
              <p className="mb-1 font-mono text-[11px] uppercase tracking-wider text-text-ink/50">
                Ticket no.
              </p>
              <p className="truncate font-mono text-xl font-semibold text-stamp">{result.short_code}</p>
              <button
                onClick={() => handleCopy(result.short_url, result.short_code)}
                className="mt-3 rounded-full border border-text-ink/20 px-3 py-1 text-xs font-medium text-text-ink/70 transition-colors hover:bg-text-ink/5"
              >
                {copiedCode === result.short_code ? "Copied" : "Copy link"}
              </button>
            </div>
          </div>
        )}

        <section className="mt-14">
          <div className="mb-3 flex items-baseline justify-between">
            <h2 className="font-mono text-sm uppercase tracking-wide text-text-muted">
              Recent tickets
            </h2>
            {history.length > 0 && (
              <span className="text-xs text-text-muted">{history.length}</span>
            )}
          </div>

          {history.length === 0 ? (
            <p className="text-sm text-text-muted">
              No tickets issued yet. Shorten your first link above.
            </p>
          ) : (
            <ul className="divide-y divide-line">
              {history.map((link) => (
                <li key={link.short_code} className="flex items-center justify-between gap-4 py-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline gap-2">
                      <span className="font-mono text-sm text-stamp-bright">{link.short_code}</span>
                      <span className="truncate text-xs text-text-muted">
                        {truncateUrl(shortUrlDisplay(link.original_url))}
                      </span>
                    </div>
                    <div className="mt-0.5 text-xs text-text-muted/70">
                      {link.clicks} {link.clicks === 1 ? "click" : "clicks"} ·{" "}
                      {relativeTime(link.created_at)}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-3">
                    <button
                      onClick={() => handleCopy(link.short_url, link.short_code)}
                      className="text-xs text-text-muted hover:text-text-bright"
                    >
                      {copiedCode === link.short_code ? "Copied" : "Copy"}
                    </button>
                    <button
                      onClick={() => handleVoid(link.short_code)}
                      title="Remove this link"
                      className="text-xs text-ember/80 hover:text-ember"
                    >
                      Void
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </main>
  );
}
