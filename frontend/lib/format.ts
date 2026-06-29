export function relativeTime(iso: string): string {
  const then = new Date(iso).getTime();
  const now = Date.now();
  const seconds = Math.max(0, Math.round((now - then) / 1000));

  if (seconds < 10) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

export function truncateUrl(url: string, max = 38): string {
  if (url.length <= max) return url;
  return `${url.slice(0, max - 1)}…`;
}

export function shortUrlDisplay(url: string): string {
  // Strip the protocol for a cleaner ticket — https://docs.claude.com -> docs.claude.com
  return url.replace(/^https?:\/\//, "");
}
