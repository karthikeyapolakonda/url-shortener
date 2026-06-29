const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export interface LinkOut {
  short_code: string;
  short_url: string;
  original_url: string;
  created_at: string;
  expires_at: string | null;
  clicks: number;
  is_active: boolean;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function parseErrorDetail(res: Response): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail) && body.detail[0]?.msg) {
      // FastAPI/Pydantic validation error shape
      return body.detail[0].msg;
    }
  } catch {
    // fall through to generic message
  }
  return `Request failed with status ${res.status}`;
}

export interface ShortenInput {
  url: string;
  customCode?: string;
  expiresInDays?: number;
}

export async function shortenUrl(input: ShortenInput): Promise<LinkOut> {
  const res = await fetch(`${API_BASE}/api/links`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      url: input.url,
      custom_code: input.customCode || undefined,
      expires_in_days: input.expiresInDays || undefined,
    }),
  });
  if (!res.ok) throw new ApiError(res.status, await parseErrorDetail(res));
  return res.json();
}

export async function fetchLinkStats(code: string): Promise<LinkOut> {
  const res = await fetch(`${API_BASE}/api/links/${encodeURIComponent(code)}`, {
    cache: "no-store",
  });
  if (!res.ok) throw new ApiError(res.status, await parseErrorDetail(res));
  return res.json();
}

export async function deleteLink(code: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/links/${encodeURIComponent(code)}`, {
    method: "DELETE",
  });
  if (!res.ok && res.status !== 404) {
    throw new ApiError(res.status, await parseErrorDetail(res));
  }
}
