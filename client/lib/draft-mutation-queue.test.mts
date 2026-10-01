import assert from "node:assert/strict";
import test from "node:test";
import { createDraftMutationQueue } from "./draft-mutation-queue.ts";

test("draft writes and clears run in invocation order for one board", async () => {
  const enqueue = createDraftMutationQueue();
  const events: string[] = [];
  let releaseWrite!: () => void;
  let markStarted!: () => void;
  const started = new Promise<void>(resolve => { markStarted = resolve; });
  const writeGate = new Promise<void>(resolve => { releaseWrite = resolve; });
  const write = enqueue("board", async () => { events.push("write-start"); markStarted(); await writeGate; events.push("write-end"); });
  const clear = enqueue("board", async () => { events.push("clear"); });
  await started;
  assert.deepEqual(events, ["write-start"]);
  releaseWrite();
  await Promise.all([write, clear]);
  assert.deepEqual(events, ["write-start", "write-end", "clear"]);
});

test("another board can proceed while a write is pending, and a failed write does not block cleanup", async () => {
  const enqueue = createDraftMutationQueue();
  let releaseWrite!: () => void;
  const writeGate = new Promise<void>(resolve => { releaseWrite = resolve; });
  const failed = enqueue("board", async () => { await writeGate; throw new Error("write failed"); });
  let cleaned = false;
  const cleanup = enqueue("board", async () => { cleaned = true; });
  await enqueue("other", async () => undefined);
  assert.equal(cleaned, false);
  releaseWrite();
  await assert.rejects(failed, /write failed/);
  await cleanup;
  assert.equal(cleaned, true);
});
