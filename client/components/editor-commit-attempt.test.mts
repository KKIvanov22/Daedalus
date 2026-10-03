import assert from "node:assert/strict";
import test from "node:test";
import type { PcbOperation } from "../lib/contracts";
import { createOrReuseCommitAttempt, pendingAfterCommit, targetOperations } from "./editor-commit-attempt.ts";

test("a new commit captures an immutable command batch and base revision", () => {
  const original = [{ operation_id: "one" }] as PcbOperation[];
  const attempt = createOrReuseCommitAttempt(null, "base-one", original, () => "commit-one");
  original.push({ operation_id: "two" } as PcbOperation);
  assert.equal(attempt.id, "commit-one");
  assert.equal(attempt.baseRevisionId, "base-one");
  assert.deepEqual(attempt.operations.map(item => item.operation_id), ["one"]);
});

test("retry retains the exact request even after further draft edits", () => {
  const first = createOrReuseCommitAttempt(null, "base-one", [{ operation_id: "one" } as PcbOperation], () => "commit-one");
  const retry = createOrReuseCommitAttempt(first, "base-two", [{ operation_id: "one" }, { operation_id: "two" }] as PcbOperation[], () => { throw new Error("A retry must not mint a new commit ID"); });
  assert.equal(retry, first);
  assert.deepEqual(retry.operations.map(item => item.operation_id), ["one"]);
});

test("an acknowledged retry leaves newer commands for a separate commit on the confirmed revision", () => {
  const firstOperation = { operation_id: "one" } as PcbOperation;
  const laterOperation = { operation_id: "two" } as PcbOperation;
  const targetIds = new Set(["one", "two"]);
  const first = createOrReuseCommitAttempt(null, "base-one", [firstOperation], () => "commit-one");
  const retry = createOrReuseCommitAttempt(first, "base-one", [firstOperation, laterOperation], () => "wrong-id");
  const remaining = pendingAfterCommit([firstOperation, laterOperation], retry);
  const second = createOrReuseCommitAttempt(null, "confirmed-base-two", targetOperations(remaining, targetIds), () => "commit-two");
  assert.equal(second.baseRevisionId, "confirmed-base-two");
  assert.equal(second.id, "commit-two");
  assert.deepEqual(second.operations.map(item => item.operation_id), ["two"]);
});
