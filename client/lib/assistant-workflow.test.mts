import assert from "node:assert/strict";
import test from "node:test";
import { assistantArtifact, assistantEventStream, assistantProxyPath, assistantRequestBodyLimit } from "./assistant-proxy-path.ts";
import { consumeAssistantEvents } from "./assistant-events.ts";
import { mergeAssistantMessages } from "./assistant-state.ts";
import type { AssistantEvent, AssistantMessage } from "./assistant-contracts.ts";

const id = "12345678-1234-1234-1234-123456789012";

test("document gateway exposes exact authenticated routes and preserves private PDF type", () => {
  for (const suffix of ["documents", "document-sources"]) assert.equal(assistantProxyPath(["boards", id, suffix], "GET", new URLSearchParams()), `/assistant/boards/${id}/${suffix}`);
  assert.equal(assistantProxyPath(["boards", id, "documents"], "POST", new URLSearchParams()), `/assistant/boards/${id}/documents`);
  for (const suffix of [[], ["events"], ["artifact"]]) assert.equal(assistantProxyPath(["documents", id, ...suffix], "GET", new URLSearchParams()), `/assistant/documents/${id}${suffix.length ? "/"+suffix[0] : ""}`);
  assert.equal(assistantProxyPath(["documents", id, "cancel"], "POST", new URLSearchParams()), `/assistant/documents/${id}/cancel`);
  assert.equal(assistantProxyPath(["boards", id, "document-sources"], "POST", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["documents", id, "artifact"], "POST", new URLSearchParams()), null);
  assert.deepEqual(assistantArtifact(["documents", id, "artifact"]), { contentType: "application/pdf", filename: `datasheet-${id}.pdf` });
  assert.equal(assistantArtifact(["documents", "../secret", "artifact"]), null);
  assert.deepEqual(assistantArtifact(["analyses", id, "artifact"]), { contentType: "application/gzip", filename: `analysis-${id}.json.gz` });
  assert.equal(assistantEventStream(["documents", id, "events"]), false);
  assert.equal(assistantRequestBodyLimit(["boards", id, "documents"]), 128*1024);
});

test("assistant gateway rejects path traversal, arbitrary endpoints and unsupported methods", () => {
  for (const parts of [["..", "auth"], ["sessions", id, "..", "..", "auth"], ["sessions", "not-an-id"], ["http:", "evil.example"], ["settings"]]) assert.equal(assistantProxyPath(parts, "GET", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["sessions", id], "DELETE", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["sessions", id, "events"], "GET", new URLSearchParams("after=4&provider=evil&url=https://evil.example")), `/assistant/sessions/${id}/events?after=4`);
});

test("analysis gateway keeps audit JSON separate from SSE and model uploads from chat", () => {
  for (const suffix of [[], ["events"], ["artifact"]]) assert.equal(assistantProxyPath(["analyses", id, ...suffix], "GET", new URLSearchParams()), `/assistant/analyses/${id}${suffix.length ? "/"+suffix[0] : ""}`);
  for (const suffix of ["window", "cancel"]) assert.equal(assistantProxyPath(["analyses", id, suffix], "POST", new URLSearchParams()), `/assistant/analyses/${id}/${suffix}`);
  assert.equal(assistantProxyPath(["analyses", id, "artifact"], "POST", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["boards", id, "analyses"], "GET", new URLSearchParams("rev=3&url=evil")), `/assistant/boards/${id}/analyses?rev=3`);
  assert.equal(assistantEventStream(["sessions", id, "events"]), true);
  assert.equal(assistantEventStream(["analyses", id, "events"]), false);
  assert.equal(assistantRequestBodyLimit(["boards", id, "scenarios"]), 8*1024*1024);
  for (const parts of [["boards", id, "tools"], ["boards", id, "analyses"], ["boards", "invalid", "scenarios"], ["boards", id, "scenarios", "extra"]]) assert.equal(assistantRequestBodyLimit(parts), 128*1024);
});

test("privacy controls expose only owned retention reads and explicit write actions", () => {
  assert.equal(assistantProxyPath(["sessions", id, "retention"], "GET", new URLSearchParams()), `/assistant/sessions/${id}/retention`);
  for (const suffix of ["retention", "delete"]) assert.equal(assistantProxyPath(["sessions", id, suffix], "POST", new URLSearchParams()), `/assistant/sessions/${id}/${suffix}`);
  assert.equal(assistantProxyPath(["sessions", id, "delete"], "GET", new URLSearchParams()), null);
  assert.equal(assistantProxyPath(["sessions", id, "purge"], "POST", new URLSearchParams()), null);
  assert.equal(assistantEventStream(["sessions", id, "retention"]), false);
});

test("deleted conversation notification closes access without advancing the durable replay cursor", async () => {
  const data = 'event: conversation_unavailable\ndata: {"sequence":0,"type":"conversation_unavailable","message_id":null,"payload":{}}\n\n';
  const events: AssistantEvent[] = [];
  await consumeAssistantEvents(new Response(data), event => events.push(event));
  assert.deepEqual(events.map(event => [event.type, event.sequence]), [["conversation_unavailable", 0]]);
});

test("scenario reuse gateway exposes exact routes and bounded queries only", () => {
  const id = "00000000-0000-0000-0000-000000000001";
  for (const parts of [["boards", id, "scenarios"], ["boards", id, "scenarios", id, "rebindings"]]) {
    assert.equal(assistantProxyPath(parts, "GET", new URLSearchParams("rev=3&cursor=opaque&url=evil")), `/assistant/${parts.join("/")}?rev=3&cursor=opaque`);
    assert.equal(assistantEventStream(parts), false);
  }
  for (const suffix of [[], ["preview"]]) {
    const parts = ["boards", id, "scenarios", id, "rebind", ...suffix];
    assert.equal(assistantProxyPath(parts, "POST", new URLSearchParams()), `/assistant/${parts.join("/")}`);
    assert.equal(assistantProxyPath(parts, "GET", new URLSearchParams()), null);
    assert.equal(assistantRequestBodyLimit(parts), 128*1024);
  }
  assert.equal(assistantProxyPath(["boards", id, "scenarios", id, "rebind", "execute"], "POST", new URLSearchParams()), null);
});

test("chunked SSE preserves Unicode and CRLF framing without treating heartbeats as data", async () => {
  const bytes = new TextEncoder().encode(': heartbeat\r\n\r\nid: 1\r\nevent: completed\r\ndata: {"sequence":1,"type":"completed","message_id":"m","payload":{"answer":"résistance µΩ"}}\r\n\r\n');
  let index = 0;
  const response = new Response(new ReadableStream({ pull(controller) { if (index < bytes.length) controller.enqueue(bytes.slice(index, ++index)); else controller.close(); } }));
  const events: AssistantEvent[] = [];
  await consumeAssistantEvents(response, event => events.push(event));
  assert.equal(events.length, 1);
  assert.equal(events[0].payload.answer, "résistance µΩ");
});

test("delayed pending response cannot replace a completed turn and history deduplicates messages", () => {
  const pending = { message_id: "m", status: "pending", created_at: "2026-10-19T00:00:00Z" } as AssistantMessage;
  const completed = { ...pending, status: "completed" } as AssistantMessage;
  assert.deepEqual(mergeAssistantMessages([completed], [pending]), [completed]);
  assert.deepEqual(mergeAssistantMessages([pending], [completed]), [completed]);
  assert.equal(mergeAssistantMessages([completed], [completed]).length, 1);
});

test("board revision notifications do not need a durable conversation sequence", async () => {
  const data = 'event: board_revision\ndata: {"sequence":0,"type":"board_revision","message_id":null,"payload":{"rev":5}}\n\n';
  const events: AssistantEvent[] = [];
  await consumeAssistantEvents(new Response(data), event => events.push(event));
  assert.equal(events[0].payload.rev, 5);
  assert.equal(events[0].sequence, 0);
});
