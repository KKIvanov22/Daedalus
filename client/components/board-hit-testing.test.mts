import assert from "node:assert/strict";
import test from "node:test";
import { hitBoardObject, isViaVisible } from "./board-hit-testing.ts";
import type { CanonicalBoard } from "../lib/contracts";

const board = {
  layers: [
    { id: "front", order: 0, kind: "copper_signal", enabled: true },
    { id: "inner", order: 1, kind: "copper_signal", enabled: true },
    { id: "back", order: 2, kind: "copper_signal", enabled: true },
  ],
  vias: [{ id: "v", position: { x: 500, y: 500 }, diameter_nm: 100, start_layer_id: "front", end_layer_id: "back" }],
  traces: [{ id: "t", layer_id: "front", width_nm: 40, segments: [{ start: { x: 0, y: 0 }, end: { x: 1000, y: 0 } }] }],
  graphics: [{ id: "g", kind: "line", layer_id: "silk", stroke_width_nm: 20, points: [{ x: 0, y: 1000 }, { x: 1000, y: 1000 }] }],
  zones: [{ id: "z", net_id: "signal", layer_ids: ["back"], outline: { vertices: [{ x: 2000, y: 2000 }, { x: 3000, y: 2000 }, { x: 3000, y: 3000 }, { x: 2000, y: 3000 }] }, holes: [], clearance_nm: 10, min_thickness_nm: 10, priority: 0, keepout: false }],
} as unknown as CanonicalBoard;

test("finds nearby vias, tracks, and graphics without grid rounding", () => {
  assert.deepEqual(hitBoardObject(board, { x: 520, y: 520 }, 25, new Set()), { kind: "via", id: "v" });
  assert.deepEqual(hitBoardObject(board, { x: 300, y: 35 }, 25, new Set()), { kind: "track", id: "t" });
  assert.deepEqual(hitBoardObject(board, { x: 300, y: 1020 }, 25, new Set()), { kind: "graphic", id: "g" });
  assert.deepEqual(hitBoardObject(board, { x: 2500, y: 2015 }, 25, new Set()), { kind: "zone", id: "z" });
});

test("ignores hidden layers and distant objects", () => {
  assert.equal(hitBoardObject(board, { x: 300, y: 35 }, 25, new Set(["front"])), null);
  assert.equal(hitBoardObject(board, { x: 300, y: 100 }, 25, new Set()), null);
  assert.equal(hitBoardObject(board, { x: 2500, y: 2015 }, 25, new Set(["back"])), null);
  assert.equal(hitBoardObject(board, { x: 2500, y: 2500 }, 25, new Set()), null);
});

test("via visibility and eraser hit-testing follow its copper layer span", () => {
  const via = board.vias[0];
  assert.equal(isViaVisible(board, via, new Set(["front", "back"])), true);
  assert.equal(isViaVisible(board, via, new Set(["front", "inner", "back"])), false);
  assert.equal(hitBoardObject(board, { x: 500, y: 500 }, 25, new Set(["front", "inner", "back"])), null);
  const blind = { ...via, start_layer_id: "front", end_layer_id: "inner" };
  assert.equal(isViaVisible(board, blind, new Set(["front", "inner"])), false);
  assert.equal(isViaVisible(board, blind, new Set(["inner", "back"])), true);
});
