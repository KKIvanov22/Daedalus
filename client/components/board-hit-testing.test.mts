import assert from "node:assert/strict";
import test from "node:test";
import { hitBoardObject } from "./board-hit-testing.ts";
import type { CanonicalBoard } from "../lib/contracts";

const board = {
  vias: [{ id: "v", position: { x: 500, y: 500 }, diameter_nm: 100 }],
  traces: [{ id: "t", layer_id: "front", width_nm: 40, segments: [{ start: { x: 0, y: 0 }, end: { x: 1000, y: 0 } }] }],
  graphics: [{ id: "g", kind: "line", layer_id: "silk", stroke_width_nm: 20, points: [{ x: 0, y: 1000 }, { x: 1000, y: 1000 }] }],
} as CanonicalBoard;

test("finds nearby vias, tracks, and graphics without grid rounding", () => {
  assert.deepEqual(hitBoardObject(board, { x: 520, y: 520 }, 25, new Set()), { kind: "via", id: "v" });
  assert.deepEqual(hitBoardObject(board, { x: 300, y: 35 }, 25, new Set()), { kind: "track", id: "t" });
  assert.deepEqual(hitBoardObject(board, { x: 300, y: 1020 }, 25, new Set()), { kind: "graphic", id: "g" });
});

test("ignores hidden layers and distant objects", () => {
  assert.equal(hitBoardObject(board, { x: 300, y: 35 }, 25, new Set(["front"])), null);
  assert.equal(hitBoardObject(board, { x: 300, y: 100 }, 25, new Set()), null);
});
