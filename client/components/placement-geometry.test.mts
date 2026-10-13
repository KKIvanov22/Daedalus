import assert from "node:assert/strict";
import test from "node:test";
import { catalogPlacementBoard, inverseOperations, placedBoard } from "./placement-geometry.ts";
import type { CanonicalBoard, PcbOperation } from "../lib/contracts";

const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const operation = (type: PcbOperation["type"], payload: Record<string, unknown>): PcbOperation => ({ operation_id: uuid(100), operation_version: 1, type, payload });
const board = (): CanonicalBoard => ({
  id: uuid(1), name: "test", schema_version: 1, revision: 1,
  constraints: { min_trace_width_nm: 150_000, min_clearance_nm: 150_000, min_via_diameter_nm: 450_000, min_drill_nm: 250_000, min_annular_ring_nm: 100_000, hole_to_hole_clearance_nm: 250_000, copper_to_edge_nm: 250_000 },
  outline: { vertices: [{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 100 }, { x: 0, y: 100 }] },
  layers: [], nets: [], terminals: [], traces: [], vias: [], components: [], component_definitions: [], footprint_definitions: [],
});

test("inverts saved net and class edits with original values", () => {
  const before = board();
  before.nets = [{ id: uuid(2), name: "GND", terminal_ids: [], class_id: uuid(3) }];
  before.net_classes = [{ id: uuid(3), name: "Default", track_width_nm: 200, clearance_nm: 200, via_diameter_nm: 600, via_drill_nm: 300 }];
  assert.deepEqual(inverseOperations(before, [operation("rename_net", { net_id: uuid(2), name: "GROUND" })])?.[0].payload, { net_id: uuid(2), name: "GND" });
  assert.deepEqual(inverseOperations(before, [operation("delete_net_class", { net_class_id: uuid(3) })])?.[0].payload, { net_class_id: uuid(3), name: "Default", track_width_nm: 200, clearance_nm: 200, via_diameter_nm: 600, via_drill_nm: 300 });
});

test("restores deleted component and its exact terminals and net assignments", () => {
  const before = board();
  before.components = [{ id: uuid(4), definition_id: uuid(5), footprint_id: uuid(6), reference: "R1", position: { x: 20, y: 30 }, rotation_degrees: 90, side: "bottom", locked: false, value: "10k", properties: { manufacturer: "Acme" } }];
  before.terminals = [{ id: uuid(7), component_id: uuid(4), pin_id: uuid(8), pad_id: uuid(9), net_id: uuid(2), position: { x: 21, y: 31 }, radius_nm: 1, layer_ids: [] }];
  const inverse = inverseOperations(before, [operation("delete_component", { component_id: uuid(4) })]);
  assert.equal(inverse?.[0].type, "place_component");
  assert.deepEqual(inverse?.[0].payload.terminal_ids, { [uuid(9)]: uuid(7) });
  assert.deepEqual(inverse?.[1].payload, { terminal_id: uuid(7), net_id: uuid(2) });
});

test("reverses placement before removing its newly added catalog entries", () => {
  const before = board();
  const inverse = inverseOperations(before, [
    operation("add_catalog_library_entry", { component_definition_version_id: uuid(5), footprint_definition_version_id: uuid(6) }),
    operation("place_component", { component_id: uuid(4) }),
  ]);
  assert.deepEqual(inverse?.map(item => item.type), ["delete_component", "remove_board_library_entry"]);
  assert.deepEqual(inverse?.[1].payload, { definition_id: uuid(5), footprint_id: uuid(6) });
});

test("restores deleted multi-segment trace and via metadata", () => {
  const before = board();
  before.traces = [{ id: uuid(10), net_id: uuid(2), layer_id: uuid(11), width_nm: 200, segments: [{ start: { x: 1, y: 1 }, end: { x: 2, y: 1 } }, { start: { x: 2, y: 1 }, end: { x: 3, y: 2 } }] }];
  before.vias = [{ id: uuid(12), net_id: uuid(2), position: { x: 3, y: 2 }, diameter_nm: 600, drill_nm: 300, start_layer_id: uuid(11), end_layer_id: uuid(13), via_type: "through" }];
  assert.deepEqual(inverseOperations(before, [operation("delete_track", { track_id: uuid(10) })])?.[0].payload.segments, before.traces[0].segments);
  assert.deepEqual(inverseOperations(before, [operation("delete_via", { via_id: uuid(12) })])?.[0].payload.start_layer_id, uuid(11));
});

test("placement maps pad-number aliases once and rejects ambiguous pins", () => {
  const before = board();
  before.component_definitions = [{ id: uuid(5), generic_type: "resistor", pins: [
    { id: uuid(8), number: "A", pad_number: "1", name: "A" },
    { id: uuid(9), number: "B", pad_number: "2", name: "B" },
  ] }];
  before.footprint_definitions = [{ id: uuid(6), name: "two-pad", pads: [
    { id: uuid(10), number: "1", local_position: { x: -2, y: 0 }, size_x_nm: 2, size_y_nm: 2, copper_layer_ids: [] },
    { id: uuid(11), number: "2", local_position: { x: 2, y: 0 }, size_x_nm: 2, size_y_nm: 2, copper_layer_ids: [] },
  ] }];
  const component = { id: uuid(4), definition_id: uuid(5), footprint_id: uuid(6), reference: "R1", position: { x: 20, y: 30 }, rotation_degrees: 0, side: "top", locked: false, value: "10k", properties: {} };
  const terminalIds = { [uuid(10)]: uuid(12), [uuid(11)]: uuid(13) };
  const placed = placedBoard(before, component, terminalIds);
  assert.deepEqual(placed.terminals.map(terminal => terminal.pin_id), [uuid(8), uuid(9)]);
  before.component_definitions[0].pins![1].pad_number = "1";
  assert.throws(() => placedBoard(before, component, terminalIds), /exactly one terminal/);
});

test("catalog placement uses server materialization defaults and preserves required pins", () => {
  const before = board();
  before.layers = [
    { id: uuid(20), order: 0, name: "Top", kind: "copper_signal", enabled: true },
    { id: uuid(21), order: 1, name: "Bottom", kind: "copper_signal", enabled: true },
  ];
  const component = {
    component_definition_id: uuid(2), component_definition_version_id: uuid(3), name: "Preferred display label", version: 4,
    payload: { generic_type: "connector", manufacturer: "Acme", mpn: "P-2", pins: [
      { pin_id: uuid(5), number: "1", required: true },
      { pin_id: uuid(6), number: "2" },
    ] },
  };
  const footprint = {
    footprint_definition_id: uuid(7), footprint_definition_version_id: uuid(8), name: "Version label", version: 3,
    payload: { name: "Connector_2", pads: [
      { pad_id: uuid(9), number: "1", x_nm: -1, y_nm: 0, size_x_nm: 2, size_y_nm: 2, copper_sides: ["top", "bottom"] },
      { pad_id: uuid(10), number: "2", x_nm: 1, y_nm: 0, size_x_nm: 2, size_y_nm: 2, copper_sides: ["bottom"] },
    ] },
  };
  const instance = { id: uuid(11), definition_id: uuid(3), footprint_id: uuid(8), reference: "J1", position: { x: 20, y: 30 }, rotation_degrees: 0, side: "top", fitted: true, locked: false, value: "Preferred display label", properties: {}, definition_version: 1, footprint_version: 1 };
  const placed = catalogPlacementBoard(before, component, footprint, instance, { [uuid(9)]: uuid(12), [uuid(10)]: uuid(13) });
  assert.equal(placed.component_definitions[0].name, "connector");
  assert.equal(placed.component_definitions[0].manufacturer, "Acme");
  assert.equal(placed.component_definitions[0].mpn, "P-2");
  assert.equal(placed.component_definitions[0].pins?.[0].required, true);
  assert.equal(placed.component_definitions[0].pins?.[0].electrical_type, "unspecified");
  assert.equal(placed.component_definitions[0].version, 1);
  assert.equal(placed.footprint_definitions[0].name, "Connector_2");
  assert.equal(placed.footprint_definitions[0].pads?.[0].terminal_number, "1");
  assert.deepEqual(placed.terminals.map(terminal => terminal.layer_ids), [[uuid(20), uuid(21)], [uuid(21)]]);
  assert.equal(before.component_definitions.length, 0);
});
