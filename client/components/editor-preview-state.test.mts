import assert from "node:assert/strict";
import test from "node:test";
import type { CanonicalBoard, PcbOperation } from "../lib/contracts";
import { previewMatchesDraft } from "./editor-preview-state.ts";

test("preview results apply only to their original base revision and command batch", () => {
  const original = {} as CanonicalBoard;
  const newer = {} as CanonicalBoard;
  const first = { operation_id: "first" } as PcbOperation;
  const second = { operation_id: "second" } as PcbOperation;
  assert.equal(previewMatchesDraft("first", [first], original, original), true);
  assert.equal(previewMatchesDraft("first", [first, second], original, original), false);
  assert.equal(previewMatchesDraft("first", [first], original, newer), false);
});
