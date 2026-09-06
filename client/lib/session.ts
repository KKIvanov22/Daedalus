import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { BackendError, backendFetch, backendJson } from "@/lib/backend";
import type { TokenResponse } from "@/lib/contracts";

const ACCESS_COOKIE = "pcb_access";
const REFRESH_COOKIE = "pcb_refresh";
const DEFAULT_REFRESH_MAX_AGE = 60 * 60 * 24 * 30;

const commonCookieOptions = {
  httpOnly: true,
  sameSite: "lax" as const,
  secure: process.env.SESSION_COOKIE_SECURE
    ? process.env.SESSION_COOKIE_SECURE === "true"
    : process.env.NODE_ENV === "production",
  path: "/",
  priority: "high" as const,
};

function refreshMaxAge() {
  const configured = Number(process.env.SESSION_REFRESH_MAX_AGE_SECONDS ?? DEFAULT_REFRESH_MAX_AGE);
  return Number.isSafeInteger(configured) && configured > 0 ? configured : DEFAULT_REFRESH_MAX_AGE;
}

export function setSessionCookies(response: NextResponse, tokens: TokenResponse) {
  response.cookies.set(ACCESS_COOKIE, tokens.access_token, {
    ...commonCookieOptions,
    maxAge: Math.max(1, tokens.access_token_expires_in),
  });
  response.cookies.set(REFRESH_COOKIE, tokens.refresh_token, {
    ...commonCookieOptions,
    maxAge: refreshMaxAge(),
  });
}

export function clearSessionCookies(response: NextResponse) {
  response.cookies.set(ACCESS_COOKIE, "", { ...commonCookieOptions, maxAge: 0 });
  response.cookies.set(REFRESH_COOKIE, "", { ...commonCookieOptions, maxAge: 0 });
}

async function tokensFromCookies() {
  const cookieStore = await cookies();
  return {
    accessToken: cookieStore.get(ACCESS_COOKIE)?.value,
    refreshToken: cookieStore.get(REFRESH_COOKIE)?.value,
  };
}

async function refreshSession(refreshToken: string) {
  return backendJson<TokenResponse>("/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
}

export async function authorizedBackendFetch(path: string, init: RequestInit, response: NextResponse) {
  const { accessToken, refreshToken } = await tokensFromCookies();
  if (!accessToken || !refreshToken) {
    throw new BackendError("Please sign in to continue.", 401);
  }

  const withToken = (token: string) => ({
    ...init,
    headers: {
      ...init.headers,
      Authorization: `Bearer ${token}`,
    },
  });

  try {
    return await backendFetch(path, withToken(accessToken));
  } catch (error) {
    if (!(error instanceof BackendError) || error.status !== 401) throw error;
  }

  try {
    const refreshed = await refreshSession(refreshToken);
    setSessionCookies(response, refreshed);
    return await backendFetch(path, withToken(refreshed.access_token));
  } catch (error) {
    clearSessionCookies(response);
    if (error instanceof BackendError && error.status === 401) {
      throw new BackendError("Your session has ended. Please sign in again.", 401);
    }
    throw error;
  }
}
