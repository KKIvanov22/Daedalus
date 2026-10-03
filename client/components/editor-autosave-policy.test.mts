import assert from "node:assert/strict";
import test from "node:test";
import { autoSaveRetryDelayMs, draftKey, hasCommitBlockingIssues, isPermanentSaveFailure } from "./editor-autosave-policy.ts";

test("draft identity changes with either the base revision or command batch", () => {
  assert.notEqual(draftKey("one", ["a"]), draftKey("two", ["a"]));
  assert.notEqual(draftKey("one", ["a"]), draftKey("one", ["a", "b"]));
});

test("only authoritative parse and structural errors block autosave", () => {
  assert.equal(hasCommitBlockingIssues([{ category: "structural", severity: "error" }]), true);
  assert.equal(hasCommitBlockingIssues([{ category: "parse", severity: "fatal" }]), true);
  assert.equal(hasCommitBlockingIssues([{ category: "drc", severity: "error" }]), false);
  assert.equal(hasCommitBlockingIssues([{ category: "structural", severity: "warning" }]), false);
});

test("permanent failures pause a draft, but conflicts and rate limits use their own recovery", () => {
  assert.equal(isPermanentSaveFailure(422), true);
  assert.equal(isPermanentSaveFailure(403), true);
  assert.equal(isPermanentSaveFailure(409), false);
  assert.equal(isPermanentSaveFailure(429), false);
  assert.equal(isPermanentSaveFailure(503), false);
});

test("transient autosave failures back off and honor Retry-After", () => {
  assert.equal(autoSaveRetryDelayMs(1), 2_000);
  assert.equal(autoSaveRetryDelayMs(2), 4_000);
  assert.equal(autoSaveRetryDelayMs(20), 60_000);
  assert.equal(autoSaveRetryDelayMs(1, "120", 1_000), 120_000);
  assert.equal(autoSaveRetryDelayMs(1, "600", 1_000), 600_000);
  assert.equal(autoSaveRetryDelayMs(1, "Thu, 01 Jan 1970 00:02:01 GMT", 1_000), 120_000);
  assert.equal(autoSaveRetryDelayMs(1, "invalid", 1_000), 2_000);
});
