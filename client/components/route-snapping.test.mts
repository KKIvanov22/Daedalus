import assert from "node:assert/strict";
import test from "node:test";
import { snapRoutePoint } from "./route-snapping.ts";
import type { CanonicalBoard } from "../lib/contracts";

const point = { x: 1_050_000, y: 1_030_000 };
const board = {
  layers: [{ id: "front", order: 0 }, { id: "back", order: 1 }],
  terminals: [
    { id: "a", net_id: "signal", layer_ids: ["front"], position: { x: 1_000_000, y: 1_000_000 }, radius_nm: 150_000 },
    { id: "b", net_id: "other", layer_ids: ["front"], position: { x: 2_000_000, y: 2_000_000 }, radius_nm: 150_000 },
  ],
  traces: [{ id: "track", net_id: "signal", layer_id: "back", width_nm: 200_000, segments: [{ start: { x: 3_000_000, y: 3_000_000 }, end: { x: 4_000_000, y: 4_000_000 } }] }],
  vias: [{ id: "via", net_id: "signal", position: { x: 5_000_000, y: 5_000_000 }, diameter_nm: 600_000, start_layer_id: "front", end_layer_id: "back" }],
} as CanonicalBoard;

test("snaps to exact same-net pads and respects copper layers", () => {
  assert.deepEqual(snapRoutePoint(board, point, "signal", "front", 100_000), { x: 1_000_000, y: 1_000_000 });
  assert.equal(snapRoutePoint(board, point, "signal", "back", 100_000), null);
  assert.equal(snapRoutePoint(board, { x: 2_000_000, y: 2_000_000 }, "signal", "front", 100_000), null);
});

test("snaps to track ends only on their layer and to vias on their span", () => {
  assert.deepEqual(snapRoutePoint(board, { x: 3_010_000, y: 3_010_000 }, "signal", "back", 100_000), { x: 3_000_000, y: 3_000_000 });
  assert.equal(snapRoutePoint(board, { x: 3_010_000, y: 3_010_000 }, "signal", "front", 100_000), null);
  assert.deepEqual(snapRoutePoint(board, { x: 5_100_000, y: 5_000_000 }, "signal", "front", 100_000), { x: 5_000_000, y: 5_000_000 });
});
