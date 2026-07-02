export interface User {
  id: number;
  email: string;
  is_active: boolean;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: User;
}

export interface LinkOut {
  short_code: string;
  short_url: string;
  original_url: string;
  created_at: string;
  expires_at: string | null;
  clicks: number;
  is_active: boolean;
}

export interface LinkListOut {
  total: number;
  items: LinkOut[];
}

export interface LinkCreateRequest {
  url: string;
  custom_code?: string;
  expires_in_days?: number;
}

export interface HealthCheck {
  status: "ok" | "degraded";
  checks: Record<string, string>;
}

export interface BackendErrorPayload {
  detail?: string | Array<{ msg?: string; loc?: unknown[]; type?: string }>;
  error?: {
    code?: string;
    message?: string;
    request_id?: string | null;
    details?: unknown;
  };
}
