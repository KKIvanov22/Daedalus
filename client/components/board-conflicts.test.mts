import assert from "node:assert/strict";
import test from "node:test";
import { overlappingDraftChanges } from "./board-conflicts.ts";
import type { CanonicalBoard, PcbOperation } from "../lib/contracts";

const board = (): CanonicalBoard => ({ id: "board", name: "test", schema_version: 1, revision: 1, constraints: { min_trace_width_nm: 150_000, min_clearance_nm: 150_000, min_via_diameter_nm: 450_000, min_drill_nm: 250_000, min_annular_ring_nm: 100_000, hole_to_hole_clearance_nm: 250_000, copper_to_edge_nm: 250_000 }, outline: { vertices: [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }] }, layers: [], nets: [{ id: "net-1", name: "GND", terminal_ids: [] }], terminals: [], traces: [], vias: [], components: [{ id: "component-1", definition_id: "definition-1", footprint_id: "footprint-1", reference: "R1", position: { x: 1, y: 1 }, rotation_degrees: 0, side: "top", locked: false, value: "1k", properties: {} }], component_definitions: [], footprint_definitions: [] });
const operation = (type: PcbOperation["type"], payload: Record<string, unknown>): PcbOperation => ({ operation_id: "operation", operation_version: 1, type, payload });

test("reports an edit to the same component, not unrelated net changes", () => {
  const base = board();
  const latest = board();
  latest.components[0].value = "2k";
  latest.nets[0].name = "GROUND";
  assert.deepEqual(overlappingDraftChanges(base, latest, [operation("move_component", { component_id: "component-1", position: { x: 2, y: 2 } })]), ["component-1"]);
  assert.deepEqual(overlappingDraftChanges(base, latest, [operation("create_net", { net_id: "net-2", name: "VCC" })]), []);
});

test("detects outline conflicts and treats legacy drafts without a base as uncertain", () => {
  const base = board();
  const latest = board();
  latest.outline.vertices[0].x = 1;
  const operations = [operation("edit_board_outline", { vertices: [] })];
  assert.deepEqual(overlappingDraftChanges(base, latest, operations), ["board:outline"]);
  assert.deepEqual(overlappingDraftChanges(null, latest, operations), ["unknown base revision"]);
});
