import assert from "node:assert/strict";
import test from "node:test";
import type { PcbOperation } from "../lib/contracts";
import { createOrReuseCommitAttempt, MAX_COMMIT_OPERATIONS, pendingAfterCommit, targetOperations, validRecoveredCommitAttempt } from "./editor-commit-attempt.ts";
import { MAX_COMMIT_BODY_BYTES } from "../lib/editor-request-limits.ts";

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

test("long drafts are committed in bounded, ordered batches", () => {
  const pending = Array.from({ length: MAX_COMMIT_OPERATIONS + 2 }, (_, index) => ({ operation_id: `op-${index}` } as PcbOperation));
  const ids = new Set(pending.map(operation => operation.operation_id));
  const first = targetOperations(pending, ids, MAX_COMMIT_OPERATIONS);
  assert.equal(first.length, MAX_COMMIT_OPERATIONS);
  const remaining = pendingAfterCommit(pending, createOrReuseCommitAttempt(null, "base", first, () => "commit"));
  assert.deepEqual(targetOperations(remaining, ids, MAX_COMMIT_OPERATIONS).map(operation => operation.operation_id), ["op-1000", "op-1001"]);
});

test("commit batches respect UTF-8 request size without reordering edits", () => {
  const pending = ["α", "β", "γ"].map((name, index) => ({ operation_id: `op-${index}`, operation_version: 1, type: "create_net", payload: { net_id: `net-${index}`, name } } as PcbOperation));
  const ids = new Set(pending.map(operation => operation.operation_id));
  const twoBytes = new TextEncoder().encode(JSON.stringify(pending.slice(0, 2))).byteLength;
  assert.deepEqual(targetOperations(pending, ids, 1_000, twoBytes).map(operation => operation.operation_id), ["op-0", "op-1"]);
  assert.deepEqual(targetOperations(pending, ids, 1_000, twoBytes - 1).map(operation => operation.operation_id), ["op-0"]);
});

test("reload recovers only an exact attempt contained in the saved draft", () => {
  const operation = { operation_id: "one", operation_version: 1, type: "delete_track", payload: { track_id: "track" } } as PcbOperation;
  const attempt = createOrReuseCommitAttempt(null, "base", [operation], () => "commit");
  assert.deepEqual(validRecoveredCommitAttempt(attempt, [operation], "base"), attempt);
  assert.equal(validRecoveredCommitAttempt(attempt, [], "base"), null);
  assert.equal(validRecoveredCommitAttempt(attempt, [operation], "other-base"), null);
  assert.equal(validRecoveredCommitAttempt({ ...attempt, operations: [{ ...operation, payload: { track_id: "other" } }] }, [operation], "base"), null);
  assert.equal(validRecoveredCommitAttempt(attempt, [{ operation_id: "newer" } as PcbOperation, operation], "base"), null);
  const excessive = { ...attempt, operations: Array.from({ length: MAX_COMMIT_OPERATIONS + 1 }, () => operation) };
  assert.equal(validRecoveredCommitAttempt(excessive, excessive.operations, "base"), null);
  const oversized = { ...attempt, operations: [{ ...operation, payload: { track_id: "x".repeat(MAX_COMMIT_BODY_BYTES) } }] };
  assert.equal(validRecoveredCommitAttempt(oversized, oversized.operations, "base"), null);
});
