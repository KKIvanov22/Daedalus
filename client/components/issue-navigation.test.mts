import assert from "node:assert/strict";
import test from "node:test";
import { buildIssueTargets, resolveIssueTarget } from "./issue-navigation.ts";

const board: Parameters<typeof buildIssueTargets>[0] = {
  id: "board", outline: { vertices: [{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 80 }, { x: 0, y: 80 }] },
  components: [{ id: "component", position: { x: 20, y: 30 }, definition_id: "definition", footprint_id: "footprint", reference: "R1", rotation_degrees: 0, side: "top", locked: false, value: "1k", properties: {} }],
  terminals: [{ id: "pad", component_id: "component", pin_id: "pin", pad_id: "pad-def", position: { x: 25, y: 30 }, net_id: "signal", layer_ids: ["front"], radius_nm: 1 }],
  traces: [{ id: "track", net_id: "signal", layer_id: "front", width_nm: 1, segments: [{ start: { x: 10, y: 10 }, end: { x: 40, y: 10 } }] }],
  vias: [{ id: "via", net_id: "signal", position: { x: 40, y: 10 }, diameter_nm: 2, start_layer_id: "front", end_layer_id: "back" }],
  layers: [{ id: "front", name: "F.Cu", kind: "copper_signal", order: 0, enabled: true }, { id: "back", name: "B.Cu", kind: "copper_signal", order: 1, enabled: true }],
  nets: [{ id: "signal", name: "SIGNAL", terminal_ids: ["pad"] }],
  graphics: [{ id: "graphic", layer_id: "front", kind: "line", points: [{ x: 10, y: 40 }, { x: 30, y: 40 }], stroke_width_nm: 1 }],
  zones: [{ id: "zone", net_id: null, layer_ids: ["back"], outline: { vertices: [{ x: 50, y: 40 }, { x: 70, y: 40 }, { x: 70, y: 60 }, { x: 50, y: 60 }] }, holes: [], clearance_nm: 1, min_thickness_nm: 1, priority: 0, keepout: true }],
};

test("resolves copper, graphics, pads, nets, and board geometry", () => {
  const targets = buildIssueTargets(board);
  assert.deepEqual(targets.get("track")?.position, { x: 25, y: 10 });
  assert.deepEqual(targets.get("track")?.object, { kind: "track", id: "track" });
  assert.deepEqual(targets.get("via")?.layerIds, ["front", "back"]);
  assert.equal(targets.get("pad")?.componentId, "component");
  assert.deepEqual(targets.get("component")?.layerIds, ["front"]);
  assert.deepEqual(targets.get("graphic")?.position, { x: 20, y: 40 });
  assert.deepEqual(targets.get("zone")?.position, { x: 60, y: 50 });
  assert.deepEqual(targets.get("zone")?.layerIds, ["back"]);
  assert.deepEqual(targets.get("zone")?.object, { kind: "zone", id: "zone" });
  assert.deepEqual(targets.get("signal")?.position, { x: 25, y: 20 });
  assert.deepEqual(targets.get("board")?.position, { x: 50, y: 40 });
});

test("prefers an explicit location and safely handles missing entities", () => {
  const targets = buildIssueTargets(board);
  assert.equal(resolveIssueTarget(targets, { entity_ids: ["missing", "track"] })?.object?.id, "track");
  assert.deepEqual(resolveIssueTarget(targets, { entity_ids: ["track"], location: [7, 9] })?.position, { x: 7, y: 9 });
  assert.deepEqual(resolveIssueTarget(targets, { location: [0, 0] })?.position, { x: 0, y: 0 });
  assert.equal(resolveIssueTarget(targets, { entity_ids: ["missing"] }), null);
  assert.equal(resolveIssueTarget(targets, { location: [NaN, 0] }), null);
});
