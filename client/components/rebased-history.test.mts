import assert from "node:assert/strict";
import test from "node:test";
import type { CanonicalBoard, PcbOperation } from "../lib/contracts";
import { rebasedDraftHistory } from "./rebased-history.ts";

test("a rebased draft can be undone to the newer canonical revision as one step", () => {
  const latest = {
    components: [], terminals: [], traces: [], vias: [],
    nets: [{ id: "other-net", name: "Other tab", terminal_ids: [] }],
  } as unknown as CanonicalBoard;
  const localEdit = { operation_id: "edit-1", operation_version: 1, type: "create_net", payload: { net_id: "local-net", name: "Local" } } as PcbOperation;
  const final = { ...latest, nets: [...latest.nets, { id: "local-net", name: "Local", terminal_ids: [] }] } as CanonicalBoard;
  const history = rebasedDraftHistory(latest, final, [localEdit]);
  assert.equal(history.board, latest);
  assert.deepEqual(history.operations, []);
  assert.deepEqual(history.forward, [localEdit]);
  assert.deepEqual(history.inverse?.map(operation => ({ type: operation.type, payload: operation.payload })), [
    { type: "delete_net", payload: { net_id: "local-net" } },
  ]);
});

test("a rebased created net stays undoable after rename and class assignment", () => {
  const latest = {
    components: [], terminals: [], traces: [], vias: [], zones: [], graphics: [],
    nets: [{ id: "other-net", name: "Other tab", terminal_ids: [] }], net_classes: [],
    component_definitions: [], footprint_definitions: [],
  } as unknown as CanonicalBoard;
  const final = { ...latest,
    nets: [...latest.nets, { id: "local-net", name: "RENAMED", class_id: "new-class", terminal_ids: [] }],
    net_classes: [{ id: "new-class", name: "Fast", track_width_nm: 200, clearance_nm: 200, via_diameter_nm: 600, via_drill_nm: 300 }],
  } as CanonicalBoard;
  const operations = [
    { type: "create_net_class", payload: { net_class_id: "new-class", name: "Fast", track_width_nm: 200, clearance_nm: 200, via_diameter_nm: 600, via_drill_nm: 300 } },
    { type: "create_net", payload: { net_id: "local-net", name: "Local" } },
    { type: "rename_net", payload: { net_id: "local-net", name: "RENAMED" } },
    { type: "assign_net_class", payload: { net_id: "local-net", class_id: "new-class" } },
  ].map((operation, index) => ({ ...operation, operation_id: `edit-${index}`, operation_version: 1 })) as PcbOperation[];
  const inverse = rebasedDraftHistory(latest, final, operations).inverse;
  assert.deepEqual(inverse?.map(operation => ({ type: operation.type, payload: operation.payload })), [
    { type: "delete_net", payload: { net_id: "local-net" } },
    { type: "delete_net_class", payload: { net_class_id: "new-class" } },
  ]);
});

test("a rebased create then delete has no invalid inverse command", () => {
  const latest = { components: [], terminals: [], traces: [], vias: [], nets: [], net_classes: [], component_definitions: [], footprint_definitions: [] } as unknown as CanonicalBoard;
  const operations = [
    { type: "create_net", payload: { net_id: "temporary", name: "Temporary" } },
    { type: "delete_net", payload: { net_id: "temporary" } },
  ].map((operation, index) => ({ ...operation, operation_id: `edit-${index}`, operation_version: 1 })) as PcbOperation[];
  assert.deepEqual(rebasedDraftHistory(latest, latest, operations).inverse, []);
});

test("a rebased placement absorbs edits to its new component and terminals", () => {
  const latest = { components: [], terminals: [], traces: [], vias: [], nets: [{ id: "existing-net", name: "Existing", terminal_ids: [] }], component_definitions: [], footprint_definitions: [] } as unknown as CanonicalBoard;
  const final = { ...latest,
    components: [{ id: "new-part", definition_id: "def", footprint_id: "foot", reference: "R1", position: { x: 10, y: 20 }, rotation_degrees: 90, side: "top", locked: true, value: "10k", properties: {} }],
    terminals: [{ id: "new-pad", component_id: "new-part", pin_id: "pin", pad_id: "pad", net_id: "existing-net", position: { x: 10, y: 20 }, radius_nm: 1, layer_ids: [] }],
  } as CanonicalBoard;
  const operations = [
    { type: "place_component", payload: { component_id: "new-part" } },
    { type: "move_component", payload: { component_id: "new-part", position: { x: 10, y: 20 } } },
    { type: "rotate_component", payload: { component_id: "new-part", rotation_degrees: 90 } },
    { type: "assign_pad_to_net", payload: { terminal_id: "new-pad", net_id: "existing-net" } },
    { type: "set_component_locked", payload: { component_id: "new-part", locked: true } },
  ].map((operation, index) => ({ ...operation, operation_id: `edit-${index}`, operation_version: 1 })) as PcbOperation[];
  assert.deepEqual(rebasedDraftHistory(latest, final, operations).inverse?.map(operation => operation.type), ["delete_component"]);
});

test("a rebased edit followed by deletion restores the original existing component", () => {
  const original = { id: "part", definition_id: "def", footprint_id: "foot", reference: "R1", position: { x: 1, y: 2 }, rotation_degrees: 0, side: "top", locked: false, value: "10k", properties: {} };
  const latest = { components: [original], terminals: [], traces: [], vias: [], nets: [], component_definitions: [], footprint_definitions: [] } as unknown as CanonicalBoard;
  const final = { ...latest, components: [] } as CanonicalBoard;
  const operations = [
    { type: "move_component", payload: { component_id: "part", position: { x: 3, y: 4 } } },
    { type: "delete_component", payload: { component_id: "part" } },
  ].map((operation, index) => ({ ...operation, operation_id: `edit-${index}`, operation_version: 1 })) as PcbOperation[];
  const inverse = rebasedDraftHistory(latest, final, operations).inverse;
  assert.deepEqual(inverse?.map(operation => operation.type), ["place_component"]);
  assert.deepEqual(inverse?.[0].payload.position, original.position);
});

test("a rebased add-and-delete track does not generate a stale delete", () => {
  const latest = { components: [], terminals: [], traces: [], vias: [], nets: [], component_definitions: [], footprint_definitions: [] } as unknown as CanonicalBoard;
  const operations = [
    { type: "add_track_segment", payload: { track_id: "track", net_id: "net", layer_id: "layer", width_nm: 200, start: { x: 1, y: 1 }, end: { x: 2, y: 1 } } },
    { type: "delete_track", payload: { track_id: "track" } },
  ].map((operation, index) => ({ ...operation, operation_id: `edit-${index}`, operation_version: 1 })) as PcbOperation[];
  assert.deepEqual(rebasedDraftHistory(latest, latest, operations).inverse, []);
});

test("a rebased zone replacement restores its original geometry with the same ID", () => {
  const original = { id: "zone", net_id: "net", layer_ids: ["front"], outline: { vertices: [{ x: 1, y: 1 }, { x: 5, y: 1 }, { x: 5, y: 5 }, { x: 1, y: 5 }] }, holes: [], clearance_nm: 150, min_thickness_nm: 150, priority: 0, keepout: false };
  const updated = { ...original, priority: 2 };
  const latest = { components: [], terminals: [], traces: [], vias: [], nets: [], zones: [original], graphics: [], net_classes: [], component_definitions: [], footprint_definitions: [] } as unknown as CanonicalBoard;
  const final = { ...latest, zones: [updated] } as CanonicalBoard;
  const operations = [
    { operation_id: "delete-zone", operation_version: 1, type: "delete_zone", payload: { zone_id: original.id } },
    { operation_id: "add-zone", operation_version: 1, type: "add_zone", payload: { zone_id: original.id, net_id: original.net_id, layer_ids: original.layer_ids, outline: original.outline.vertices, holes: [], clearance_nm: original.clearance_nm, min_thickness_nm: original.min_thickness_nm, priority: updated.priority, keepout: false } },
  ] as PcbOperation[];
  const inverse = rebasedDraftHistory(latest, final, operations).inverse;
  assert.deepEqual(inverse?.map(operation => operation.type), ["delete_zone", "add_zone"]);
  assert.equal(inverse?.[1].payload.zone_id, original.id);
  assert.equal(inverse?.[1].payload.priority, original.priority);
});
