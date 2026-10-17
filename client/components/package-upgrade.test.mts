import assert from "node:assert/strict";
import test from "node:test";
import type { CanonicalBoard, PcbOperation } from "../lib/contracts.ts";
import { packageReplacementOperations, suggestPackageMapping, type UpgradePackage } from "./package-upgrade.ts";
import { inverseOperations } from "./placement-geometry.ts";
import { rebasedDraftHistory } from "./rebased-history.ts";
import { overlappingDraftChanges } from "./board-conflicts.ts";

const component = { id: "component", definition_id: "old-definition", footprint_id: "old-footprint", reference: "R1", position: { x: 20_000_000, y: 20_000_000 }, rotation_degrees: 0, side: "top", locked: false, value: "1k", properties: {} };
const pins = [1, 2].map(number => ({ id: `old-pin-${number}`, number: String(number), name: String(number) }));
const pads = [1, 2].map(number => ({ id: `old-pad-${number}`, number: String(number), local_position: { x: number === 1 ? -1_270_000 : 1_270_000, y: 0 }, size_x_nm: 1_900_000, size_y_nm: 1_900_000, copper_layer_ids: ["front", "back"] }));
const terminals = [1, 2].map(number => ({ id: `terminal-${number}`, pin_id: `old-pin-${number}`, pad_id: `old-pad-${number}`, component_id: component.id, position: { x: 20_000_000 + pads[number - 1].local_position.x, y: 20_000_000 }, radius_nm: 950_000, layer_ids: ["front", "back"], net_id: "signal" }));
const base = { components: [component], component_definitions: [{ id: "old-definition", generic_type: "resistor", pins }], footprint_definitions: [{ id: "old-footprint", name: "legacy", pads }], terminals, nets: [], traces: [], vias: [] } as unknown as CanonicalBoard;
const target: UpgradePackage = { component_definition: { id: "new-definition", generic_type: "resistor", pins: pins.map(pin => ({ ...pin, id: pin.id.replace("old", "new") })) }, footprint_definition: { id: "new-footprint", name: "real", pads: pads.map((pad, i) => ({ ...pad, id: pad.id.replace("old", "new"), local_position: { x: i * 7_620_000, y: 0 } })) } };
let sequence = 0;
const id = () => `op-${++sequence}`;

test("replacement suggests unique logical matches and requires a complete bijection", () => {
  const mapping = suggestPackageMapping(base, component.id, target);
  assert.deepEqual(mapping, { "terminal-1": "new-pad-1", "terminal-2": "new-pad-2" });
  assert.throws(() => packageReplacementOperations(base, component.id, target, { ...mapping, "terminal-2": "new-pad-1" }, id), /distinct/);
  const operations = packageReplacementOperations(base, component.id, target, mapping, id);
  assert.equal(operations[1].payload.source_footprint_id, "old-footprint");
  const inverse = inverseOperations(base, operations)!;
  assert.deepEqual(inverse.map(item => item.type), ["replace_component_package", "remove_board_library_entry"]);
  assert.deepEqual(inverse[0].payload.terminal_map, { "terminal-1": "old-pad-1", "terminal-2": "old-pad-2" });
});

test("duplicate ground pins do not receive an arbitrary automatic mapping", () => {
  const ground = { ...base, component_definitions: [{ ...base.component_definitions[0], pins: pins.map(pin => ({ ...pin, name: "GND" })) }] };
  const targetGround = { ...target, component_definition: { ...target.component_definition, pins: target.component_definition.pins!.map(pin => ({ ...pin, name: "GND" })) } };
  assert.deepEqual(suggestPackageMapping(ground, component.id, targetGround), { "terminal-1": "", "terminal-2": "" });
});

test("recovered replacements sharing one library remove it only after every component inverse", () => {
  const second = { ...component, id: "second" };
  const original: CanonicalBoard = { ...base, components: [component, second], terminals: [...terminals, ...terminals.map(terminal => ({ ...terminal, id: `second-${terminal.id}`, component_id: second.id }))] };
  const operations = original.components.flatMap(item => packageReplacementOperations(original, item.id, target, suggestPackageMapping(original, item.id, target), id));
  const final = { ...original, component_definitions: [...original.component_definitions, target.component_definition], footprint_definitions: [...original.footprint_definitions, target.footprint_definition], components: original.components.map(item => ({ ...item, definition_id: "new-definition", footprint_id: "new-footprint" })) };
  const inverse = rebasedDraftHistory(original, final, operations).inverse!;
  assert.deepEqual(inverse.map(item => item.type), ["replace_component_package", "replace_component_package", "remove_board_library_entry"]);
  assert.deepEqual(inverse.at(-1)!.payload, { definition_id: "new-definition", footprint_id: "new-footprint" });
});

test("a recovered upgrade and undo cycle leaves only unused library cleanup", () => {
  const forward = packageReplacementOperations(base, component.id, target, suggestPackageMapping(base, component.id, target), id);
  const inverseReplacement = inverseOperations(base, forward)![0];
  const final = { ...base, component_definitions: [...base.component_definitions, target.component_definition], footprint_definitions: [...base.footprint_definitions, target.footprint_definition] };
  assert.deepEqual(rebasedDraftHistory(base, final, [...forward, inverseReplacement]).inverse!.map(item => item.type), ["remove_board_library_entry"]);
});

test("a remote terminal assignment is reported as an overlapping package edit", () => {
  const operations: PcbOperation[] = packageReplacementOperations(base, component.id, target, suggestPackageMapping(base, component.id, target), id);
  const changed = { ...base, terminals: terminals.map((terminal, i) => i === 0 ? { ...terminal, net_id: "other" } : terminal) };
  assert.deepEqual(overlappingDraftChanges(base, changed, operations), ["terminal-1"]);
});
