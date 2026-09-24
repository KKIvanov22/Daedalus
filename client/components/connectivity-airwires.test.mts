import assert from "node:assert/strict";
import test from "node:test";
import { airwiresForBoard } from "./connectivity-airwires.ts";
import type { CanonicalBoard } from "../lib/contracts";

function board(): CanonicalBoard {
  const terminals = [1, 2, 3].map(index => ({ id: `pad-${index}`, component_id: `part-${index}`, pin_id: `pin-${index}`, pad_id: `footprint-pad-${index}`, net_id: "net", position: { x: index * 1_000_000, y: 1_000_000 }, radius_nm: 150_000, layer_ids: ["front"] }));
  return { id: "board", name: "test", schema_version: 1, revision: 1, constraints: { min_trace_width_nm: 150_000, min_clearance_nm: 150_000, min_via_diameter_nm: 450_000, min_drill_nm: 250_000, min_annular_ring_nm: 100_000, hole_to_hole_clearance_nm: 250_000, copper_to_edge_nm: 250_000 }, outline: { vertices: [] }, layers: [], nets: [{ id: "net", name: "VCC", terminal_ids: terminals.map(item => item.id) }], terminals, traces: [], vias: [], components: [], component_definitions: [], footprint_definitions: [] };
}

test("draws only physical-island gaps, not every pair of logical pads", () => {
  const pcb = board();
  const wires = airwiresForBoard(pcb, { islands: [["pad-1", "pad-2", "trace-1"], ["pad-3"]] });
  assert.equal(wires.length, 1);
  assert.equal(wires[0].net_id, "net");
  assert.deepEqual(airwiresForBoard(pcb, { islands: [["pad-1", "pad-2", "pad-3"]] }), []);
});

test("waits for authoritative connectivity after an optimistic edit", () => {
  assert.deepEqual(airwiresForBoard(board(), undefined), []);
});
