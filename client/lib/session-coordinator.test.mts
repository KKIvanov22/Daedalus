import assert from "node:assert/strict";
import test from "node:test";
import { coordinatedSessionFetch, type SessionTransport } from "./session-coordinator.ts";

/** FIFO shared/exclusive scheduler modeling the browser's origin-wide lock. */
function lockManager(): SessionTransport["lock"] {
  const queue: { mode: string; action: () => Promise<Response>; resolve: (value: Response) => void; reject: (error: unknown) => void }[] = [];
  let readers = 0, writer = false;
  function drain() {
    if (writer) return;
    while (queue.length) {
      const next = queue[0];
      if (next.mode === "exclusive" && readers > 0) return;
      queue.shift();
      if (next.mode === "exclusive") writer = true;
      else readers++;
      Promise.resolve().then(next.action).then(next.resolve, next.reject).finally(() => {
        if (next.mode === "exclusive") writer = false;
        else readers--;
        drain();
      });
      if (writer) return;
    }
  }
  return (mode, action) => new Promise((resolve, reject) => { queue.push({ mode, action, resolve, reject }); drain(); });
}

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>(done => { resolve = done; });
  return { promise, resolve };
}

function fixture() {
  let generation = "initial", access = false, rotations = 0;
  const transport: SessionTransport = {
    lock: lockManager(), generation: () => generation, changed: () => { generation += "+"; },
    send: async path => {
      if (path === "/api/auth/logout") { access = false; return new Response(null, { status: 204 }); }
      if (path === "/api/auth/session" && !access) { rotations++; access = true; }
      return Response.json({}, { status: access ? 200 : 401 });
    },
  };
  return { transport, rotations: () => rotations };
}

test("parallel expired-access requests across tab transports rotate exactly once", async () => {
  const { transport, rotations } = fixture();
  const secondTab = { ...transport };
  const results = await Promise.all(Array.from({ length: 20 }, (_, index) => coordinatedSessionFetch(`/api/boards/${index}`, undefined, index % 2 ? transport : secondTab)));
  assert.ok(results.every(result => result.status === 200));
  assert.equal(rotations(), 1);
});

test("parallel explicit session checks share the renewed browser cookies", async () => {
  const { transport, rotations } = fixture();
  const results = await Promise.all(Array.from({ length: 8 }, () => coordinatedSessionFetch("/api/auth/session", undefined, { ...transport })));
  assert.ok(results.every(result => result.ok));
  assert.equal(rotations(), 1);
});

test("healthy requests are concurrent rather than globally serialized", async () => {
  const { transport } = fixture();
  const bothStarted = deferred(), release = deferred();
  let started = 0;
  transport.send = async () => { if (++started === 2) bothStarted.resolve(); await release.promise; return Response.json({}); };
  const first = coordinatedSessionFetch("/api/one", undefined, transport);
  const second = coordinatedSessionFetch("/api/two", undefined, transport);
  await bothStarted.promise;
  assert.equal(started, 2);
  release.resolve();
  await Promise.all([first, second]);
});

test("logout prevents queued old-session mutations from renewing or crossing accounts", async () => {
  const { transport } = fixture();
  const started = deferred(), release = deferred();
  const calls: string[] = [];
  transport.send = async path => {
    calls.push(path);
    if (path === "/api/edit") { started.resolve(); await release.promise; return Response.json({}, { status: 401 }); }
    return new Response(null, { status: 204 });
  };
  const mutation = coordinatedSessionFetch("/api/edit", { method: "POST" }, transport);
  await started.promise;
  const logout = coordinatedSessionFetch("/api/auth/logout", { method: "POST" }, transport);
  release.resolve();
  assert.equal((await logout).status, 204);
  assert.equal((await mutation).status, 401);
  assert.deepEqual(calls, ["/api/edit", "/api/auth/logout"]);
});

test("failed non-authentication operations are never retried", async () => {
  for (const status of [403, 409, 422, 429, 503]) {
    const { transport } = fixture();
    let calls = 0;
    transport.send = async () => { calls++; return Response.json({}, { status }); };
    assert.equal((await coordinatedSessionFetch("/api/edit", { method: "POST" }, transport)).status, status);
    assert.equal(calls, 1);
  }
});

test("failed refresh is returned without replaying the mutation again", async () => {
  const { transport } = fixture();
  const calls: string[] = [];
  transport.send = async path => { calls.push(path); return Response.json({}, { status: path === "/api/auth/session" ? 503 : 401 }); };
  assert.equal((await coordinatedSessionFetch("/api/edit", { method: "POST" }, transport)).status, 503);
  assert.deepEqual(calls, ["/api/edit", "/api/edit", "/api/auth/session"]);
});

test("identity changes fail before network submission if the cross-tab boundary cannot persist", async () => {
  const { transport } = fixture();
  let calls = 0;
  transport.changed = () => { throw new Error("Storage blocked"); };
  transport.send = async () => { calls++; return Response.json({}); };
  await assert.rejects(coordinatedSessionFetch("/api/auth/login", { method: "POST" }, transport), /Storage blocked/);
  assert.equal(calls, 0);
});
