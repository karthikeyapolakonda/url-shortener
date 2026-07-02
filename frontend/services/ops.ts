import { api, unwrap } from "@/lib/api";
import type { HealthCheck } from "@/types/api";

export async function getHealth(): Promise<HealthCheck> {
  return unwrap(api.get<HealthCheck>("/health"));
}

export async function getLiveHealth(): Promise<HealthCheck> {
  return unwrap(api.get<HealthCheck>("/health/live"));
}

export async function getReadyHealth(): Promise<HealthCheck> {
  return unwrap(api.get<HealthCheck>("/health/ready"));
}

export async function getMetrics(): Promise<string> {
  return unwrap(
    api.get<string>("/metrics", {
      responseType: "text",
      transformResponse: [(data) => data],
    }),
  );
}
