import assert from "node:assert/strict";
import test from "node:test";
import { hasCommittedForward, needsCommittedUndo, splitForwardByCommit } from "./editor-save-history.ts";

test("an unsent edit can be removed from the pending draft without an inverse", () => {
  assert.equal(needsCommittedUndo(false, [{ operation_id: "delete" }], null), false);
  assert.equal(needsCommittedUndo(false, [{ operation_id: "delete" }], new Set(["other"])), false);
});

test("an in-flight edit needs an inverse before the save response arrives", () => {
  assert.equal(needsCommittedUndo(false, [{ operation_id: "delete" }], new Set(["delete"])), true);
  assert.equal(needsCommittedUndo(false, [{ operation_id: "one" }, { operation_id: "two" }], new Set(["one"])), true);
  assert.equal(needsCommittedUndo(true, [{ operation_id: "delete" }], null), true);
});

test("any saved operation makes a grouped undo step compensating", () => {
  const forward = [{ operation_id: "one" }, { operation_id: "two" }];
  assert.equal(hasCommittedForward(forward, new Set(["one"])), true);
  assert.equal(hasCommittedForward(forward, new Set(["other"])), false);
});

test("a partial save separates server-committed commands from its unsaved tail", () => {
  const forward = [{ operation_id: "first" }, { operation_id: "second" }, { operation_id: "third" }];
  const split = splitForwardByCommit(forward, new Set(["first", "second"]));
  assert.deepEqual(split.committed.map(operation => operation.operation_id), ["first", "second"]);
  assert.deepEqual(split.unsaved.map(operation => operation.operation_id), ["third"]);
});
