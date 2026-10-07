import assert from "node:assert/strict";
import test from "node:test";
import { netHasBoardReferences } from "./net-references.ts";
import type { CanonicalBoard } from "../lib/contracts";

test("a copper zone keeps its assigned net in use", () => {
  const board = { terminals: [], traces: [], vias: [], zones: [{ net_id: "power" }] } as unknown as CanonicalBoard;
  assert.equal(netHasBoardReferences(board, "power"), true);
  assert.equal(netHasBoardReferences(board, "unused"), false);
  assert.equal(netHasBoardReferences({ ...board, zones: [] }, "power"), false);
});
