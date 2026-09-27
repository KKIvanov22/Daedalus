import assert from "node:assert/strict";
import test from "node:test";
import { enabledCopperLayers, isRouteJunction, snapRoutePoint, viaAtJunction } from "./route-snapping.ts";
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

test("route completion requires an exact same-net junction on the active layer", () => {
  assert.equal(isRouteJunction(board, point, "signal", "front"), false);
  assert.equal(isRouteJunction(board, { x: 1_000_000, y: 1_000_000 }, "signal", "front"), true);
  assert.equal(isRouteJunction(board, { x: 3_000_000, y: 3_000_000 }, "signal", "front"), false);
  assert.equal(isRouteJunction(board, { x: 3_000_000, y: 3_000_000 }, "signal", "back"), true);
  assert.equal(isRouteJunction(board, { x: 5_000_000, y: 5_000_000 }, "other", "front"), false);
});

test("layer transitions reuse only exact same-net vias covering both layers", () => {
  const position = { x: 5_000_000, y: 5_000_000 };
  assert.equal(viaAtJunction(board, position, "signal", "front", "back")?.id, "via");
  assert.equal(viaAtJunction(board, position, "signal", "back", "front")?.id, "via");
  assert.equal(viaAtJunction(board, { ...position, x: position.x + 1 }, "signal", "front", "back"), undefined);
  assert.equal(viaAtJunction(board, position, "other", "front", "back"), undefined);
  assert.equal(viaAtJunction(board, position, "signal", "front", "missing"), undefined);
  const extended = { ...board, layers: [...board.layers, { id: "outer", name: "Outer", order: 2, kind: "copper_signal", enabled: true }] };
  assert.equal(viaAtJunction(extended, position, "signal", "front", "outer"), undefined);
});

test("routing layers follow stack order, excluding disabled and non-copper layers", () => {
  const layers = [
    { id: "back", name: "B.Cu", order: 4, kind: "copper_signal", enabled: true },
    { id: "off", name: "Off", order: 2, kind: "copper_signal", enabled: false },
    { id: "silk", name: "Silk", order: 1, kind: "silkscreen", enabled: true },
    { id: "front", name: "F.Cu", order: 0, kind: "copper_signal", enabled: true },
    { id: "inner", name: "Inner", order: 3, kind: "copper_plane", enabled: true },
  ];
  assert.deepEqual(enabledCopperLayers({ ...board, layers }).map(layer => layer.id), ["front", "inner", "back"]);
  assert.equal(layers[0].id, "back");
});
