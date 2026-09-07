import type { Project, User } from "@/lib/contracts";

export class ClientApiError extends Error {
  constructor(message: string, public readonly status: number, public readonly retryAfter?: string | null) {
    super(message);
    this.name = "ClientApiError";
  }
}

async function request<T>(path: string, init?: RequestInit) {
  let response: Response;
  try {
    response = await fetch(path, { ...init, credentials: "same-origin", headers: { Accept: "application/json", ...init?.headers } });
  } catch {
    throw new ClientApiError("Unable to reach the application. Please check your connection.", 503);
  }
  const payload = (await response.json().catch(() => ({}))) as { error?: string } & T;
  if (!response.ok) throw new ClientApiError(payload.error ?? "Something went wrong. Please try again.", response.status, response.headers.get("Retry-After"));
  return payload;
}

export const clientApi = {
  session: async () => (await request<{ user: User }>("/api/auth/session")).user,
  login: (payload: { email: string; password: string; cookie_consent: boolean }) => request<{ user: User }>("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  register: (payload: { email: string; username: string; display_name: string; password: string; cookie_consent: boolean }) => request<{ user: User }>("/api/auth/register", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  logout: () => request<Record<string, never>>("/api/auth/logout", { method: "POST" }),
  projects: async () => (await request<{ projects: Project[] }>("/api/projects")).projects,
  createProject: async (payload: { name: string; description: string }) => (await request<{ project: Project }>("/api/projects", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) })).project,
};
