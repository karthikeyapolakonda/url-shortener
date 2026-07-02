import { api, unwrap } from "@/lib/api";
import type { TokenResponse, User } from "@/types/api";

export async function registerUser(payload: {
  email: string;
  password: string;
}): Promise<TokenResponse> {
  return unwrap(api.post<TokenResponse>("/api/auth/register", payload));
}

export async function loginUser(payload: {
  email: string;
  password: string;
}): Promise<TokenResponse> {
  const body = new URLSearchParams();
  body.set("username", payload.email);
  body.set("password", payload.password);

  return unwrap(
    api.post<TokenResponse>("/api/auth/login", body, {
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
      },
    }),
  );
}

export async function getCurrentUser(): Promise<User> {
  return unwrap(api.get<User>("/api/auth/me"));
}
