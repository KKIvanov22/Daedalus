import { BackendError } from "./backend.ts";
import type { TokenResponse } from "./contracts";

type SessionTokens = { accessToken?: string; refreshToken?: string };
type SessionActions<T> = {
  request: (accessToken: string) => Promise<T>;
  refresh: (refreshToken: string) => Promise<TokenResponse>;
  update: (tokens: TokenResponse) => void;
  clear: () => void;
};

/** A missing access cookie is normal expiry, not proof that the session ended. */
export async function fetchWithSession<T>(tokens: SessionTokens, actions: SessionActions<T>, allowRefresh = true): Promise<T> {
  if (tokens.accessToken) {
    try {
      return await actions.request(tokens.accessToken);
    } catch (error) {
      if (!(error instanceof BackendError) || error.status !== 401) throw error;
    }
  }
  if (!allowRefresh || !tokens.refreshToken) throw new BackendError("Please renew your session to continue.", 401);
  let refreshed: TokenResponse;
  try {
    refreshed = await actions.refresh(tokens.refreshToken);
  } catch (error) {
    if (error instanceof BackendError && error.status === 401) {
      actions.clear();
      throw new BackendError("Your session has ended. Please sign in again.", 401);
    }
    // A timeout, rate limit, or unavailable backend is not a logout.
    throw error;
  }
  actions.update(refreshed);
  // Keep rotated cookies even if the authenticated operation returns 403/409/503.
  // Never replay a mutation on non-authentication errors.
  return actions.request(refreshed.access_token);
}
