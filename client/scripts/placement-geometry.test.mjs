import test from "node:test";
import assert from "node:assert/strict";
import { componentContains, deletedBoard, footprintBounds, movedBoard, placedBoard, transformedBoard, inversePlacementOperations } from "../components/placement-geometry.ts";

const footprint = { id: "fp", body_outline: { vertices: [{ x: -10, y: -30 }, { x: 10, y: 30 }].map(p => ({ x: p.x * 1e6, y: p.y * 1e6 })) }, pads: [] };
const component = { id: "part", footprint_id: "fp", position: { x: 50e6, y: 50e6 }, rotation_degrees: 90, side: "top", locked: false };
const board = { components: [component], footprint_definitions: [footprint], terminals: [{ id: "pad", component_id: "part", position: { x: 45e6, y: 51e6 }, net_id: "power" }, { id: "other", component_id: "other", position: { x: 1, y: 2 } }] };

test("footprint hit testing includes the rotated board body away from its centre", () => {
  assert.equal(componentContains(board, component, { x: 75e6, y: 50e6 }), true);
  assert.equal(componentContains(board, component, { x: 50e6, y: 75e6 }), false);
});
test("bottom side hit testing mirrors asymmetric local bounds", () => {
  const asymmetric = { ...footprint, body_outline: { vertices: [{ x: 0, y: 0 }, { x: 20e6, y: 5e6 }] } };
  const bottom = { ...component, rotation_degrees: 0, side: "bottom" };
  assert.equal(componentContains({ ...board, footprint_definitions: [asymmetric] }, bottom, { x: 35e6, y: 52e6 }), true);
  assert.equal(componentContains({ ...board, footprint_definitions: [asymmetric] }, bottom, { x: 65e6, y: 52e6 }), false);
});
test("moving preserves nets and translates terminals without changing the source board", () => {
  const moved = movedBoard(board, "part", { x: 60e6, y: 40e6 });
  assert.deepEqual(moved.terminals[0].position, { x: 55e6, y: 41e6 });
  assert.equal(moved.terminals[0].net_id, "power");
  assert.equal(moved.terminals[1], board.terminals[1]);
  assert.deepEqual(board.components[0].position, { x: 50e6, y: 50e6 });
});
test("locked components cannot move", () => {
  const locked = { ...board, components: [{ ...component, locked: true }] };
  assert.equal(movedBoard(locked, "part", { x: 0, y: 0 }), locked);
});
test("preview dimensions include pad copper beyond the body", () => {
  const bounds = footprintBounds({ ...footprint, pads: [{ local_position: { x: 12e6, y: 0 }, size_x_nm: 2e6, size_y_nm: 2e6 }] });
  assert.equal(bounds.maxX, 13e6);
  assert.equal(bounds.maxY - bounds.minY, 60e6);
});

test("committed movement and rotation have compensating commands for persistent undo", () => {
  const operations = [{ type: "move_component", payload: { component_id: "part", position: { x: 0, y: 0 } } }, { type: "rotate_component", payload: { component_id: "part", rotation_degrees: 180 } }];
  const inverse = inversePlacementOperations(board, operations);
  assert.equal(inverse[0].type, "rotate_component");
  assert.equal(inverse[0].payload.rotation_degrees, 90);
  assert.deepEqual(inverse[1].payload.position, { x: 50e6, y: 50e6 });
  assert.equal(inversePlacementOperations(board, [{type:"create_net",payload:{}}]), undefined);
});
test("placement undo deletes only the placed instance", () => {
  assert.deepEqual(inversePlacementOperations(board, [{type:"place_component",payload:{component_id:"new"}}]), [{type:"delete_component",payload:{component_id:"new"}}]);
});

test("placement creates addressable terminals and rotation keeps their IDs and nets", () => {
  const complete = { ...board, components: [], terminals: [], component_definitions: [{ id: "definition", pins: [{ id: "pin-1", number: "1" }] }], footprint_definitions: [{ id: "footprint", pads: [{ id: "pad-1", number: "1", local_position: { x: 1e6, y: 0 }, size_x_nm: 1e6, size_y_nm: 1e6, copper_layer_ids: ["top"] }] }], nets: [{ id: "power", terminal_ids: [] }] };
  const part = { ...component, definition_id: "definition", footprint_id: "footprint", rotation_degrees: 0, position: { x: 5e6, y: 5e6 } };
  const placed = placedBoard(complete, part, { "pad-1": "terminal-1" });
  assert.deepEqual(placed.terminals[0].position, { x: 6e6, y: 5e6 });
  const connected = { ...placed, terminals: [{ ...placed.terminals[0], net_id: "power" }], nets: [{ id: "power", terminal_ids: ["terminal-1"] }] };
  const rotated = transformedBoard(connected, "part", 90, "top");
  assert.equal(rotated.terminals[0].id, "terminal-1");
  assert.equal(rotated.terminals[0].net_id, "power");
  assert.deepEqual(rotated.terminals[0].position, { x: 5e6, y: 6e6 });
  const deleted = deletedBoard(rotated, new Set(["part"]));
  assert.deepEqual(deleted.terminals, []);
  assert.deepEqual(deleted.nets[0].terminal_ids, []);
});
