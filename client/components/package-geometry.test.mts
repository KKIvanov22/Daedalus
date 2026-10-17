import assert from "node:assert/strict";
import test from "node:test";
import type { CanonicalBoard, FootprintPad } from "../lib/contracts.ts";
import { packageBounds, padOutline, terminalPadPolygons } from "./package-geometry.ts";
import { routeClearanceIssue, viaClearanceIssue } from "./routing-clearance.ts";
import { componentPadLayers } from "./placement-geometry.ts";

const pad: FootprintPad = { id: "pad", number: "1", local_position: { x: 0, y: 0 }, size_x_nm: 4_000_000, size_y_nm: 1_000_000, shape: "rect", copper_layer_ids: ["front"] };
const board = {
  components: [{ id: "component", footprint_id: "footprint", position: { x: 10_000_000, y: 10_000_000 }, side: "top", rotation_degrees: 0 }],
  footprint_definitions: [{ id: "footprint", name: "test", pads: [pad] }],
  terminals: [{ id: "terminal", component_id: "component", pad_id: "pad", position: { x: 10_000_000, y: 10_000_000 }, radius_nm: 2_000_000, layer_ids: ["front"], net_id: "other" }],
  layers: [{ id: "front", order: 0, kind: "copper_signal", enabled: true }, { id: "back", order: 1, kind: "copper_signal", enabled: true }],
  nets: [], vias: [], traces: [], constraints: { min_clearance_nm: 150_000 },
} as unknown as CanonicalBoard;

test("package bounds include rotated pads and actual circle radii", () => {
  const bounds = packageBounds({ id: "footprint", name: "test", pads: [{ ...pad, rotation_degrees: 90 }], graphics: [{ kind: "circle", layer: "silkscreen", points: [{ x: 5_000_000, y: 0 }], radius_nm: 2_000_000 }] });
  assert.equal(bounds.maxX, 7_000_000);
  assert.equal(bounds.minY, -2_000_000);
  assert.ok(Math.abs(bounds.minX + 500_000) < .001);
});

test("bottom-side reflection precedes component rotation for asymmetric pads", () => {
  const transformed = { ...board, components: [{ ...board.components[0], side: "bottom", rotation_degrees: 90 }], footprint_definitions: [{ ...board.footprint_definitions[0], pads: [{ ...pad, local_position: { x: 2_000_000, y: 1_000_000 } }] }] };
  const vertices = terminalPadPolygons(transformed).get("terminal")!.vertices;
  assert.ok(vertices.some(point => Math.abs(point.x - 9_500_000) < .001 && Math.abs(point.y - 10_000_000) < .001));
  assert.ok(vertices.every(point => point.x >= 8_500_000 - .001 && point.x <= 9_500_000 + .001 && point.y >= 6_000_000 - .001 && point.y <= 10_000_000 + .001));
  assert.deepEqual(componentPadLayers(board, ["front"], "bottom"), ["back"]);
  assert.deepEqual(componentPadLayers(board, ["front", "back"], "bottom"), ["back", "front"]);
});

test("rounded and custom pad outlines retain package dimensions", () => {
  for (const shape of ["oval", "roundrect"] as const) {
    const outline = padOutline({ ...pad, shape });
    assert.equal(Math.max(...outline.map(point => point.x)), 2_000_000);
    assert.equal(Math.min(...outline.map(point => point.y)), -500_000);
  }
  assert.deepEqual(padOutline({ ...pad, shape: "custom", custom_outline: [{ x: 0, y: 0 }, { x: 2, y: 0 }, { x: 1, y: 3 }] }), [{ x: 0, y: 0 }, { x: 2, y: 0 }, { x: 1, y: 3 }]);
});

test("routing and via clearance follow rectangular copper instead of its enclosing circle", () => {
  assert.equal(routeClearanceIssue(board, [{ start: { x: 9_000_000, y: 11_000_000 }, end: { x: 11_000_000, y: 11_000_000 } }], "signal", "front", 200_000), null);
  assert.match(routeClearanceIssue(board, [{ start: { x: 9_000_000, y: 10_700_000 }, end: { x: 11_000_000, y: 10_700_000 } }], "signal", "front", 200_000) ?? "", /pad/);
  assert.equal(viaClearanceIssue(board, { x: 10_000_000, y: 11_200_000 }, "signal", 600_000, 300_000, "front", "back"), null);
});
