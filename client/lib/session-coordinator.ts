import {LOCAL_IDENTITY_CHANGE,SESSION_GENERATION_KEY,SESSION_LOCK} from "./session-identity.ts";

type LockMode = "shared" | "exclusive";
export type SessionTransport = {
  lock: (mode: LockMode, action: () => Promise<Response>) => Promise<Response>;
  send: (path: string, init?: RequestInit) => Promise<Response>;
  generation: () => string;
  changed: () => void;
};

const sessionPath = "/api/auth/session";
const identityPaths = new Set(["/api/auth/login", "/api/auth/register", "/api/auth/logout"]);
const changedSession = () => Response.json({ error: "Your session changed in another tab. Reload before continuing." }, { status: 401 });

/** Only cookie-changing calls are exclusive; normal requests stay concurrent. */
export async function coordinatedSessionFetch(path: string, init: RequestInit | undefined, transport: SessionTransport): Promise<Response> {
  const generation = transport.generation();
  if (identityPaths.has(path)) {
    return transport.lock("exclusive", async () => {
      // Persist the boundary before changing cookies. If storage is unavailable,
      // do not sign into a new account while old queued operations remain valid.
      transport.changed();
      return transport.send(path, init);
    });
  }
  const guarded = (action: () => Promise<Response>) => transport.generation() === generation ? action() : Promise.resolve(changedSession());
  if (path === sessionPath) return transport.lock("exclusive", () => guarded(() => transport.send(path, init)));

  const response = await transport.lock("shared", () => guarded(() => transport.send(path, init)));
  if (response.status !== 401) return response;
  return transport.lock("exclusive", () => guarded(async () => {
    // Another tab may already have renewed the cookies while this call waited.
    const retried = await transport.send(path, init);
    if (retried.status !== 401) return retried;
    const session = await transport.send(sessionPath, { method: "GET", signal: init?.signal });
    if (!session.ok) return session;
    return transport.send(path, init);
  }));
}

export class SessionCoordinationError extends Error {}

export function browserSessionFetch(path: string, init?: RequestInit): Promise<Response> {
  // Fail visibly rather than racing refresh tokens in insecure/unsupported contexts.
  if (typeof navigator === "undefined" || !navigator.locks) {
    throw new SessionCoordinationError("This workspace requires a current browser over HTTPS (or localhost) for secure multi-tab sessions.");
  }
  const storageError = () => new SessionCoordinationError("Site storage is unavailable. Enable storage for this workspace to use secure multi-tab sessions.");
  const generation = () => {
    try { return window.localStorage.getItem(SESSION_GENERATION_KEY) ?? ""; }
    catch { throw storageError(); }
  };
  return coordinatedSessionFetch(path, init, {
    lock: async (mode, action) => await navigator.locks.request(SESSION_LOCK, { mode, signal: init?.signal ?? undefined }, action),
    send: (url, options) => {
      const headers = new Headers(options?.headers);
      if (!headers.has("Accept")) headers.set("Accept", "application/json");
      return fetch(url, { ...options, headers, credentials: "same-origin", cache: "no-store" });
    },
    generation,
    changed: () => {
      try { window.localStorage.setItem(SESSION_GENERATION_KEY, crypto.randomUUID()); }
      catch { throw storageError(); }
      window.dispatchEvent(new Event(LOCAL_IDENTITY_CHANGE));
    },
  });
}
