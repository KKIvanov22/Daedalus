import assert from "node:assert/strict";
import test from "node:test";
import { BackendError, backendFetch } from "./backend.ts";
import { fetchWithSession } from "./session-flow.ts";
import type { TokenResponse } from "./contracts";

const renewed = { access_token: "renewed-access", refresh_token: "renewed-refresh", access_token_expires_in: 900 } as TokenResponse;

function fixture() {
  const events: string[] = [];
  return {
    events,
    actions: {
      request: async (token: string) => { events.push(`request:${token}`); return "ok"; },
      refresh: async (token: string) => { events.push(`refresh:${token}`); return renewed; },
      update: (tokens: TokenResponse) => { assert.equal(tokens, renewed); events.push("update"); },
      clear: () => { events.push("clear"); },
    },
  };
}

test("normal browser access-cookie expiry refreshes before sending the operation", async () => {
  const { actions, events } = fixture();
  assert.equal(await fetchWithSession({ refreshToken: "refresh" }, actions), "ok");
  assert.deepEqual(events, ["refresh:refresh", "update", "request:renewed-access"]);
});

test("ordinary API handlers never rotate or clear shared browser cookies", async () => {
  const { actions, events } = fixture();
  await assert.rejects(fetchWithSession({ refreshToken: "refresh" }, actions, false), { status: 401 });
  assert.equal(events.length, 0);
  actions.request = async token => { events.push(`request:${token}`); throw new BackendError("Expired", 401); };
  await assert.rejects(fetchWithSession({ accessToken: "expired", refreshToken: "refresh" }, actions, false), { status: 401 });
  assert.deepEqual(events, ["request:expired"]);
});

test("valid access works without requiring a refresh cookie", async () => {
  const { actions, events } = fixture();
  assert.equal(await fetchWithSession({ accessToken: "valid" }, actions), "ok");
  assert.deepEqual(events, ["request:valid"]);
});

test("an expired access token retries once after rotation", async () => {
  const { actions, events } = fixture();
  actions.request = async token => { events.push(`request:${token}`); if (token === "expired") throw new BackendError("Expired", 401); return "ok"; };
  assert.equal(await fetchWithSession({ accessToken: "expired", refreshToken: "refresh" }, actions), "ok");
  assert.deepEqual(events, ["request:expired", "refresh:refresh", "update", "request:renewed-access"]);
});

test("temporary refresh failures and rate limits preserve session credentials", async () => {
  for (const failure of [new BackendError("Unavailable", 503), new BackendError("Rate limited", 429), new Error("network failure")]) {
    const { actions, events } = fixture();
    actions.refresh = async () => { throw failure; };
    await assert.rejects(fetchWithSession({ refreshToken: "refresh" }, actions), error => error === failure);
    assert.deepEqual(events, []);
  }
});

test("only rejected refresh credentials clear the cookies", async () => {
  const { actions, events } = fixture();
  actions.refresh = async () => { throw new BackendError("Revoked", 401); };
  await assert.rejects(fetchWithSession({ refreshToken: "revoked" }, actions), { status: 401 });
  assert.deepEqual(events, ["clear"]);
});

test("downstream errors retain rotated tokens without another refresh or mutation retry", async () => {
  for (const status of [401, 403, 409, 422, 429, 503]) {
    const { actions, events } = fixture();
    actions.request = async token => { events.push(`request:${token}`); throw new BackendError("Operation failed", status); };
    await assert.rejects(fetchWithSession({ refreshToken: "refresh" }, actions), { status });
    assert.deepEqual(events, ["refresh:refresh", "update", "request:renewed-access"]);
  }
});

test("non-authentication errors never replay an existing authenticated mutation", async () => {
  for (const status of [403, 409, 422, 429, 503]) {
    const { actions, events } = fixture();
    actions.request = async token => { events.push(`request:${token}`); throw new BackendError("Operation failed", status); };
    await assert.rejects(fetchWithSession({ accessToken: "valid", refreshToken: "refresh" }, actions), { status });
    assert.deepEqual(events, ["request:valid"]);
  }
});

test("missing credentials fail without calling the backend", async () => {
  const { actions, events } = fixture();
  await assert.rejects(fetchWithSession({}, actions), { status: 401 });
  assert.deepEqual(events, []);
});

test("backend transport preserves Headers instances including authorization", async t => {
  const originalUrl = process.env.BACKEND_API_URL;
  process.env.BACKEND_API_URL = "http://backend.test";
  t.after(() => { if (originalUrl === undefined) delete process.env.BACKEND_API_URL; else process.env.BACKEND_API_URL = originalUrl; });
  t.mock.method(globalThis, "fetch", async (_input: unknown, init: RequestInit) => {
    const headers = new Headers(init.headers);
    assert.equal(headers.get("Authorization"), "Bearer test-token");
    assert.equal(headers.get("Content-Type"), "application/json");
    assert.equal(headers.get("Accept"), "application/json");
    assert.equal(init.cache, "no-store");
    return new Response("{}", { status: 200 });
  });
  await backendFetch("/test", { headers: new Headers({ Authorization: "Bearer test-token", "Content-Type": "application/json" }) });
});
