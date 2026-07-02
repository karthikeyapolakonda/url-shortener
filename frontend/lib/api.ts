import axios, { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";

import { clearStoredToken, getStoredToken } from "@/lib/storage";
import type { BackendErrorPayload } from "@/types/api";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_URL ?? "https://url-shortener-backend-sm51.onrender.com"
).replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  code?: string;
  requestId?: string | null;
  details?: unknown;
  retryAfter?: string;

  constructor(
    status: number,
    message: string,
    options: {
      code?: string;
      requestId?: string | null;
      details?: unknown;
      retryAfter?: string;
    } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = options.code;
    this.requestId = options.requestId;
    this.details = options.details;
    this.retryAfter = options.retryAfter;
  }
}

export const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 20000,
  headers: {
    Accept: "application/json",
  },
});

function firstValidationMessage(detail: BackendErrorPayload["detail"]): string | null {
  if (!Array.isArray(detail)) return null;
  return detail.find((item) => typeof item.msg === "string")?.msg ?? null;
}

function messageFromPayload(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== "object") return fallback;

  const body = payload as BackendErrorPayload;
  if (body.error?.message) return body.error.message;
  if (typeof body.detail === "string") return body.detail;
  return firstValidationMessage(body.detail) ?? fallback;
}

function normalizeAxiosError(error: unknown): ApiError {
  if (axios.isAxiosError(error)) {
    const axiosError = error as AxiosError<BackendErrorPayload>;
    const status = axiosError.response?.status ?? 0;
    const fallback =
      status === 0
        ? "Network error. Check your connection and try again."
        : `Request failed with status ${status}`;
    const data = axiosError.response?.data;

    return new ApiError(status, messageFromPayload(data, fallback), {
      code: data?.error?.code,
      requestId: data?.error?.request_id,
      details: data?.error?.details,
      retryAfter: axiosError.response?.headers["retry-after"],
    });
  }

  if (error instanceof Error) {
    return new ApiError(0, error.message);
  }

  return new ApiError(0, "Unexpected error. Please try again.");
}

api.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  const token = getStoredToken();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error: unknown) => {
    const normalized = normalizeAxiosError(error);
    if (normalized.status === 401 && typeof window !== "undefined") {
      clearStoredToken();
      window.dispatchEvent(new CustomEvent("auth:unauthorized"));
    }
    return Promise.reject(normalized);
  },
);

export async function unwrap<T>(request: Promise<AxiosResponse<T>>): Promise<T> {
  const response = await request;
  return response.data;
}
