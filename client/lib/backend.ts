import type { TokenResponse } from "@/lib/contracts";

export class BackendError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly retryAfter?: string | null,
  ) {
    super(message);
    this.name = "BackendError";
  }
}

function backendUrl() {
  const value = process.env.BACKEND_API_URL;
  if (!value) {
    throw new Error("BACKEND_API_URL is not configured.");
  }

  return value.replace(/\/$/, "");
}

function errorMessage(value: unknown) {
  if (typeof value === "object" && value !== null && "detail" in value) {
    const detail = value.detail;
    if (typeof detail === "string") return detail;
  }

  return "The service could not complete that request.";
}

export async function backendFetch(path: string, init: RequestInit = {}) {
  let response: Response;
  const baseUrl = backendUrl();

  try {
    response = await fetch(`${baseUrl}${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...init.headers,
      },
    });
  } catch {
    throw new BackendError("The service is temporarily unavailable. Please try again.", 503);
  }

  if (response.ok) return response;

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    // The public error below is deliberately generic when the upstream response is malformed.
  }

  throw new BackendError(errorMessage(body), response.status, response.headers.get("Retry-After"));
}

export async function backendJson<T>(path: string, init: RequestInit = {}) {
  const response = await backendFetch(path, init);
  return (await response.json()) as T;
}

export async function authenticate(path: "/auth/login" | "/auth/register", payload: Record<string, string>) {
  return backendJson<TokenResponse>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
