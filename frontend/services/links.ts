import { api, unwrap } from "@/lib/api";
import type { LinkCreateRequest, LinkListOut, LinkOut } from "@/types/api";

export async function createLink(payload: LinkCreateRequest): Promise<LinkOut> {
  return unwrap(api.post<LinkOut>("/api/links", payload));
}

export async function listLinks(params: { skip?: number; limit?: number } = {}): Promise<LinkListOut> {
  return unwrap(
    api.get<LinkListOut>("/api/links", {
      params: {
        skip: params.skip ?? 0,
        limit: params.limit ?? 20,
      },
    }),
  );
}

export async function getLinkStats(shortCode: string): Promise<LinkOut> {
  return unwrap(api.get<LinkOut>(`/api/links/${encodeURIComponent(shortCode)}`));
}

export async function deleteLink(shortCode: string): Promise<void> {
  await api.delete(`/api/links/${encodeURIComponent(shortCode)}`);
}
