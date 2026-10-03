import assert from "node:assert/strict";
import test from "node:test";
import { needsCommittedUndo } from "./editor-save-history.ts";

test("an unsent edit can be removed from the pending draft without an inverse", () => {
  assert.equal(needsCommittedUndo(false, [{ operation_id: "delete" }], null), false);
  assert.equal(needsCommittedUndo(false, [{ operation_id: "delete" }], new Set(["other"])), false);
});

test("an in-flight edit needs an inverse before the save response arrives", () => {
  assert.equal(needsCommittedUndo(false, [{ operation_id: "delete" }], new Set(["delete"])), true);
  assert.equal(needsCommittedUndo(false, [{ operation_id: "one" }, { operation_id: "two" }], new Set(["one"])), false);
  assert.equal(needsCommittedUndo(true, [{ operation_id: "delete" }], null), true);
});
