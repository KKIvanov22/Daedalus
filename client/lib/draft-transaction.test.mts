import assert from "node:assert/strict";
import test from "node:test";
import { committedDraftRequest } from "./draft-transaction.ts";

function fixture() {
  const tx = { oncomplete: null, onabort: null, onerror: null, error: null, abort() { aborted = true; } } as unknown as IDBTransaction;
  const request = { result: "draft", error: null, onsuccess: null, onerror: null } as unknown as IDBRequest<string>;
  let aborted = false;
  const fire = (type: "complete" | "abort" | "error") => tx[`on${type}`]?.call(tx, new Event(type));
  return { tx, request, fire, aborted: () => aborted };
}

test("request success does not claim a durable draft before transaction commit", async () => {
  const { tx, request, fire } = fixture();
  let settled = false;
  const result = committedDraftRequest(tx, () => request).then(value => { settled = true; return value; });
  request.onsuccess?.call(request, new Event("success"));
  await Promise.resolve();
  assert.equal(settled, false);
  fire("complete");
  assert.equal(await result, "draft");
});

test("a transaction abort after request success rejects the draft write", async () => {
  const { tx, request, fire } = fixture();
  const result = committedDraftRequest(tx, () => request);
  request.onsuccess?.call(request, new Event("success"));
  fire("abort");
  await assert.rejects(result, /aborted/);
});

test("transaction and individual request failures propagate", async () => {
  for (const source of ["transaction", "request"]) {
    const { tx, request, fire } = fixture();
    const result = committedDraftRequest(tx, () => request);
    if (source === "transaction") fire("error");
    else request.onerror?.call(request, new Event("error"));
    await assert.rejects(result, /failed/);
  }
});

test("synchronous errors abort partial multi-request operations", async () => {
  const { tx, aborted } = fixture();
  await assert.rejects(committedDraftRequest(tx, () => { throw new Error("Clone failed"); }), /Clone failed/);
  assert.equal(aborted(), true);
});
