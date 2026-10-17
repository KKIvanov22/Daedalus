import assert from "node:assert/strict";
import test from "node:test";
import { hasPlatedLayerTransition, routeClearanceIssue, viaClearanceIssue } from "./routing-clearance.ts";
import type { CanonicalBoard } from "../lib/contracts";

const board: CanonicalBoard = {
  id: "board", name: "clearance test", schema_version: 1, revision: 1,
  outline: { vertices: [] }, components: [], component_definitions: [], footprint_definitions: [],
  constraints: { min_trace_width_nm: 150_000, min_clearance_nm: 150_000, min_via_diameter_nm: 450_000, min_drill_nm: 250_000, min_annular_ring_nm: 100_000, hole_to_hole_clearance_nm: 250_000, copper_to_edge_nm: 250_000 },
  layers: [{ id: "front", order: 0, name: "F.Cu", kind: "copper_signal", enabled: true }, { id: "back", order: 1, name: "B.Cu", kind: "copper_signal", enabled: true }],
  nets: [{ id: "signal", name: "SIGNAL", terminal_ids: [] }, { id: "other", name: "OTHER", terminal_ids: [], class_id: "power" }],
  net_classes: [{ id: "power", name: "Power", track_width_nm: 200_000, clearance_nm: 400_000, via_diameter_nm: 700_000, via_drill_nm: 300_000 }],
  terminals: [{ id: "pad", component_id: "component", pin_id: "pin", pad_id: "footprint-pad", net_id: "other", position: { x: 3_000_000, y: 1_000_000 }, radius_nm: 150_000, layer_ids: ["front"] }],
  traces: [{ id: "track", net_id: "other", layer_id: "front", width_nm: 200_000, segments: [{ start: { x: 1_000_000, y: 3_000_000 }, end: { x: 5_000_000, y: 3_000_000 } }] }],
  vias: [{ id: "via", net_id: "other", position: { x: 7_000_000, y: 3_000_000 }, diameter_nm: 700_000, drill_nm: 300_000, start_layer_id: "front", end_layer_id: "back" }],
};

const line = (x: number, y: number) => [{ start: { x, y }, end: { x: x + 1_000_000, y } }];

test("package holes follow bottom-side transforms and protect routes and via drills", () => {
  const drilled: CanonicalBoard = { ...board, terminals: [], traces: [], vias: [],
    components: [{ id: "mechanical", definition_id: "definition", footprint_id: "footprint", reference: "H1", position: { x: 10_000_000, y: 10_000_000 }, side: "bottom", rotation_degrees: 90, locked: false, value: "", properties: {} }],
    footprint_definitions: [{ id: "footprint", name: "mount", pads: [{ id: "hole", number: "", local_position: { x: 2_000_000, y: 1_000_000 }, size_x_nm: 2_000_000, size_y_nm: 2_000_000, drill_nm: 2_000_000, plated: false, copper_layer_ids: [] }] }],
  };
  // Mirror then rotate puts the physical hole at (9, 8) mm.
  for (const layer of ["front", "back"]) {
    assert.match(routeClearanceIssue(drilled, line(8_000_000, 8_000_000), "signal", layer, 200_000) ?? "", /non-plated/);
    assert.equal(routeClearanceIssue(drilled, line(8_000_000, 9_250_000), "signal", layer, 200_000), null);
    assert.match(routeClearanceIssue(drilled, line(8_000_000, 9_249_999), "signal", layer, 200_000) ?? "", /non-plated/);
  }
  assert.match(viaClearanceIssue(drilled, { x: 10_000_000, y: 8_000_000 }, "signal", 600_000, 300_000, "front", "back") ?? "", /hole-to-hole/);
  const plated = { ...drilled, footprint_definitions: [{ ...drilled.footprint_definitions[0], pads: [{ ...drilled.footprint_definitions[0].pads![0], plated: true, copper_layer_ids: ["front", "back"] }] }] };
  assert.match(viaClearanceIssue(plated, { x: 10_000_000, y: 8_000_000 }, "signal", 600_000, 300_000, "front", "back") ?? "", /hole-to-hole/);
});

test("routing can reuse a same-net plated pad or via without adding a duplicate drill", () => {
  const through: CanonicalBoard = { ...board, vias: [], terminals: [{ ...board.terminals[0], net_id: "signal", layer_ids: ["front", "back"] }],
    components: [{ id: "component", definition_id: "definition", footprint_id: "footprint", reference: "J1", position: board.terminals[0].position, side: "top", rotation_degrees: 0, locked: false, value: "", properties: {} }],
    footprint_definitions: [{ id: "footprint", name: "header", pads: [{ id: "footprint-pad", number: "1", local_position: { x: 0, y: 0 }, size_x_nm: 300_000, size_y_nm: 300_000, drill_nm: 100_000, copper_layer_ids: ["front", "back"] }] }],
  };
  assert.equal(hasPlatedLayerTransition(through, board.terminals[0].position, "signal", "front", "back"), true);
  assert.equal(hasPlatedLayerTransition(through, board.terminals[0].position, "other", "front", "back"), false);
  const smd = { ...through, footprint_definitions: [{ ...through.footprint_definitions[0], pads: [{ ...through.footprint_definitions[0].pads![0], drill_nm: null }] }] };
  assert.equal(hasPlatedLayerTransition(smd, board.terminals[0].position, "signal", "front", "back"), false);
  assert.equal(hasPlatedLayerTransition(board, board.vias[0].position, "other", "front", "back"), true);
});

test("route preflight checks foreign pads, tracks, vias, and net-class clearance", () => {
  assert.match(routeClearanceIssue(board, line(2_000_000, 1_500_000), "signal", "front", 200_000) ?? "", /pad/);
  assert.match(routeClearanceIssue(board, line(2_000_000, 3_500_000), "signal", "front", 200_000) ?? "", /track/);
  assert.match(routeClearanceIssue(board, line(6_000_000, 3_500_000), "signal", "front", 200_000) ?? "", /via/);
  assert.equal(routeClearanceIssue(board, line(2_000_000, 3_500_000), "signal", "back", 200_000), null);
  assert.equal(routeClearanceIssue(board, line(2_000_000, 3_500_000), "other", "front", 200_000), null);
});

test("via preflight checks copper and drill clearances across its layers", () => {
  assert.match(viaClearanceIssue(board, { x: 3_000_000, y: 1_500_000 }, "signal", 600_000, 300_000, "front", "back") ?? "", /pad/);
  assert.match(viaClearanceIssue(board, { x: 2_000_000, y: 3_550_000 }, "signal", 600_000, 300_000, "front", "back") ?? "", /track/);
  assert.match(viaClearanceIssue(board, { x: 7_900_000, y: 3_000_000 }, "signal", 600_000, 300_000, "front", "back") ?? "", /via/);
  assert.equal(viaClearanceIssue(board, { x: 9_000_000, y: 8_000_000 }, "signal", 600_000, 300_000, "front", "back"), null);
});

test("broad-phase rejection keeps exact clearance boundaries unchanged", () => {
  assert.match(routeClearanceIssue(board, line(2_000_000, 1_649_999), "signal", "front", 200_000) ?? "", /pad/);
  assert.equal(routeClearanceIssue(board, line(2_000_000, 1_650_000), "signal", "front", 200_000), null);
  const stricterBoard: CanonicalBoard = { ...board, net_classes: [{ ...board.net_classes![0], clearance_nm: 600_000 }] };
  assert.match(routeClearanceIssue(stricterBoard, line(2_000_000, 1_650_000), "signal", "front", 200_000) ?? "", /pad/);
  assert.match(viaClearanceIssue(board, { x: 3_000_000, y: 1_849_999 }, "signal", 600_000, 300_000, "front", "back") ?? "", /pad/);
  assert.equal(viaClearanceIssue(board, { x: 3_000_000, y: 1_850_000 }, "signal", 600_000, 300_000, "front", "back"), null);
  const distantBoard: CanonicalBoard = { ...board, terminals: [], vias: [], traces: Array.from({ length: 2_000 }, (_, index) => ({
    id: `distant-${index}`, net_id: "other", layer_id: "front", width_nm: 200_000,
    segments: [{ start: { x: 100_000_000 + index * 1_000_000, y: 100_000_000 }, end: { x: 100_500_000 + index * 1_000_000, y: 100_000_000 } }],
  })) };
  assert.equal(routeClearanceIssue(distantBoard, line(2_000_000, 2_000_000), "signal", "front", 200_000), null);
});

test("route and via preflight respect keepout geometry, copper width, layers, and zone holes", () => {
  const square = (min: number, max: number) => ({ vertices: [{ x: min, y: min }, { x: max, y: min }, { x: max, y: max }, { x: min, y: max }] });
  const protectedBoard: CanonicalBoard = {
    ...board, terminals: [], traces: [], vias: [],
    keepouts: [{ id: "keepout", layer_ids: ["front"], geometry: square(4_000_000, 6_000_000) }],
    zones: [{ id: "zone", net_id: null, layer_ids: ["back"], outline: square(3_000_000, 7_000_000), holes: [square(4_000_000, 6_000_000)], clearance_nm: 150_000, min_thickness_nm: 150_000, priority: 0, keepout: true }],
  };
  const crossing = [{ start: { x: 3_000_000, y: 5_000_000 }, end: { x: 7_000_000, y: 5_000_000 } }];
  assert.match(routeClearanceIssue(protectedBoard, crossing, "signal", "front", 200_000) ?? "", /keepout/);
  assert.match(routeClearanceIssue(protectedBoard, line(3_000_000, 3_950_000), "signal", "front", 200_000) ?? "", /keepout/);
  assert.equal(routeClearanceIssue(protectedBoard, line(7_000_000, 8_000_000), "signal", "front", 200_000), null);
  assert.match(routeClearanceIssue(protectedBoard, crossing, "signal", "back", 200_000) ?? "", /keepout zone/);
  assert.equal(routeClearanceIssue(protectedBoard, line(4_500_000, 5_000_000), "signal", "back", 200_000), null);
  assert.match(viaClearanceIssue(protectedBoard, { x: 5_000_000, y: 5_000_000 }, "signal", 600_000, 300_000, "front", "back") ?? "", /keepout/);
  assert.equal(viaClearanceIssue(protectedBoard, { x: 8_000_000, y: 8_000_000 }, "signal", 600_000, 300_000, "front", "back"), null);
});
