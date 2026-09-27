/** Live local-stack regression. Creates one isolated QA account; never logs credentials. */
import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";

const base = new URL(process.env.SESSION_TEST_ORIGIN ?? "http://127.0.0.1:3000");
if (!["127.0.0.1", "localhost", "[::1]"].includes(base.hostname)) throw new Error("Session regression is restricted to a local test stack.");
const jar = new Map();
function applyCookies(response, target = jar) {
  for (const cookie of response.headers.getSetCookie()) {
    const pair = cookie.split(";", 1)[0], separator = pair.indexOf("=");
    const name = pair.slice(0, separator), value = pair.slice(separator + 1);
    if (cookie.toLowerCase().includes("max-age=0")) target.delete(name);
    else target.set(name, value);
    assert.match(cookie, /HttpOnly/i);
    assert.match(cookie, /SameSite=Lax/i);
  }
}
async function request(path, options = {}, cookies = jar) {
  const headers = new Headers(options.headers);
  headers.set("Origin", base.origin);
  headers.set("Cookie", [...cookies].map(([name, value]) => `${name}=${value}`).join("; "));
  return fetch(new URL(path, base), { ...options, headers });
}
const suffix = randomUUID().replaceAll("-", "");
const registered = await request("/api/auth/register", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ email: `session-${suffix}@example.com`, username: `session_${suffix.slice(0, 20)}`, display_name: "Session regression QA", password: randomBytes(32).toString("base64url"), cookie_consent: true }),
});
assert.equal(registered.status, 201, "QA account registration failed");
applyCookies(registered);
assert.equal(jar.size, 2);
const initialRefresh = jar.get("pcb_refresh");

jar.delete("pcb_access"); // Model normal browser expiry, without changing server TTLs.
const refreshed = await request("/api/auth/session");
assert.equal(refreshed.status, 200, "Missing access cookie must use valid refresh credentials");
applyCookies(refreshed);
assert.ok(jar.has("pcb_access"));
assert.notEqual(jar.get("pcb_refresh"), initialRefresh);

jar.delete("pcb_access");
const oldRefresh = jar.get("pcb_refresh");
const denied = await request(`/api/boards/${randomUUID()}`);
assert.equal(denied.status, 404, "A nonexistent/unowned board must remain inaccessible");
assert.equal(denied.headers.get("Cache-Control"), "no-store");
applyCookies(denied);
assert.ok(jar.has("pcb_access"), "Error response dropped the rotated access cookie");
assert.notEqual(jar.get("pcb_refresh"), oldRefresh, "Error response dropped the rotated refresh cookie");
assert.equal((await request("/api/auth/session")).status, 200, "Session must survive a downstream error");

jar.set("pcb_access", "invalid-access-token");
const recovered = await request("/api/auth/session");
assert.equal(recovered.status, 200, "Rejected access JWT must refresh once");
applyCookies(recovered);

const replay = await request("/api/auth/session", {}, new Map([["pcb_refresh", initialRefresh]]));
assert.equal(replay.status, 401, "Consumed refresh tokens must remain rejected");
assert.equal(replay.headers.getSetCookie().length, 2, "Rejected credentials must expire both cookies");
assert.ok(replay.headers.getSetCookie().every(cookie => /Max-Age=0/i.test(cookie)));
assert.equal((await request("/api/auth/session", {}, new Map())).status, 401);
assert.equal((await request("/api/auth/session")).status, 200, "A rejected old token must not affect the current session");

const logout = await request("/api/auth/logout", { method: "POST" });
assert.equal(logout.status, 204);
applyCookies(logout);
assert.equal(jar.size, 0);
console.log("PASS: expired/missing access cookie, refresh rotation, error-response cookies, access recovery, replay rejection, logout.");
