import assert from "node:assert/strict";
import test from "node:test";
import { createLatestPreviewQueue } from "./editor-preview-queue.ts";

const flush = () => new Promise<void>(resolve => setImmediate(resolve));

test("only the latest pending preview runs after the active request", async () => {
  const queue = createLatestPreviewQueue();
  const events: string[] = [];
  let finishFirst!: () => void;
  queue.submit(() => new Promise<void>(resolve => {
    events.push("first");
    finishFirst = resolve;
  }));
  queue.submit(async () => { events.push("stale"); });
  queue.submit(async () => { events.push("latest"); });
  assert.deepEqual(events, ["first"]);
  finishFirst();
  await flush();
  assert.deepEqual(events, ["first", "latest"]);
});

test("clearing a queued preview does not interrupt the active request", async () => {
  const queue = createLatestPreviewQueue();
  const events: string[] = [];
  let finishFirst!: () => void;
  queue.submit(() => new Promise<void>(resolve => { finishFirst = resolve; events.push("first"); }));
  queue.submit(async () => { events.push("discarded"); });
  queue.clear();
  finishFirst();
  await flush();
  assert.deepEqual(events, ["first"]);
});

test("a failed preview does not strand the newest draft", async () => {
  const queue = createLatestPreviewQueue();
  const events: string[] = [];
  let rejectFirst!: (reason: Error) => void;
  queue.submit(() => new Promise<void>((_resolve, reject) => { rejectFirst = reject; }));
  queue.submit(async () => { events.push("latest"); });
  rejectFirst(new Error("preview unavailable"));
  await flush();
  assert.deepEqual(events, ["latest"]);
});
