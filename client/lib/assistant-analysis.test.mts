import assert from "node:assert/strict";
import test from "node:test";
import type { CanonicalBoard } from "./contracts.ts";
import type { SpiceCircuit, SpiceElement, WaveformWindow } from "./assistant-analysis-contracts.ts";
import { spiceBoardChoices, spiceCircuitIssues, spiceElementIssues } from "./assistant-spice-board.ts";
import { analysisRunFromForm } from "./assistant-analysis-input.ts";
import { waveformPlot } from "./assistant-waveform-view.ts";

function fixture(): { board: CanonicalBoard; circuit: SpiceCircuit } {
  const components = ["V1", "R1"].map((reference, index) => ({ id: reference, definition_id: `definition-${index}`, footprint_id: "footprint", reference, position: { x: index*1000000, y: 1000000 }, rotation_degrees: 0, side: "top", fitted: true, locked: false, value: index ? "Do not infer a model from this free text" : "5V", properties: {} }));
  const definitions = components.map((component, index) => ({ id: component.definition_id, generic_type: index ? "resistor" : "voltage_source", pins: [{ id: `logical-${index}-plus`, number: "1", name: "+" }, { id: `logical-${index}-minus`, number: "2", name: "-" }] }));
  const terminals = components.flatMap((component, index) => definitions[index].pins.map((pin, number) => ({ id: `terminal-${index}-${number}`, component_id: component.id, pin_id: pin.id, pad_id: `physical-${index}-${number}`, net_id: number ? "ground" : "supply", position: { x: index*1000000, y: number*1000000 }, radius_nm: 150000, layer_ids: ["front"] })));
  const board: CanonicalBoard = { id: "board", name: "Canonical pin mapping fixture", schema_version: 1, revision: 1, constraints: { min_trace_width_nm: 150000, min_clearance_nm: 150000, min_via_diameter_nm: 450000, min_drill_nm: 250000, min_annular_ring_nm: 100000, hole_to_hole_clearance_nm: 250000, copper_to_edge_nm: 250000 }, outline: { vertices: [] }, layers: [], nets: [{ id: "supply", name: "IN", terminal_ids: [] }, { id: "ground", name: "GND", terminal_ids: [] }], terminals, traces: [], vias: [], components, component_definitions: definitions, footprint_definitions: [] };
  const elements: SpiceElement[] = [{ component_id: "V1", positive_pin_id: definitions[0].pins[0].id, negative_pin_id: definitions[0].pins[1].id, source_note: "Explicit source hypothesis", model: "voltage_source", waveform_v: { kind: "dc", value: 0 }, ac_magnitude_v: 0, ac_phase_deg: 0 }, { component_id: "R1", positive_pin_id: definitions[1].pins[0].id, negative_pin_id: definitions[1].pins[1].id, source_note: "Explicit resistor hypothesis", model: "resistor", resistance_ohm: 1000 }];
  return { board, circuit: { reference_net_id: "ground", elements, excluded_devices: [], observe_net_ids: ["supply"], observe_voltage_source_ids: ["V1"], scope_component_ids: null, boundary_assumptions: null } };
}

test("model choices preserve logical pin IDs across physical pads without parsing free-text values", () => {
  const { board, circuit } = fixture();
  board.terminals.push({ ...board.terminals[0], id: "stacked-pad", pad_id: "other-physical-pad" });
  const choices = spiceBoardChoices(board);
  assert.equal(choices.componentById.get("V1")!.pins[0].padCount, 2);
  assert.deepEqual(choices.componentById.get("V1")!.pins[0].netIds, ["supply"]);
  assert.equal(choices.componentById.get("R1")!.pins[0].id, "logical-1-plus");
  assert.deepEqual(spiceCircuitIssues(choices, circuit), []);
  board.terminals.at(-1)!.net_id = "ground";
  assert.ok(spiceCircuitIssues(spiceBoardChoices(board), circuit).some(value => value.includes("unambiguous")));
});

test("partial coverage requires an explicit scope and boundary assumptions; zero excitation is a valid specified input", () => {
  const { board, circuit } = fixture(), choices = spiceBoardChoices(board);
  const sourceOnly = { ...circuit, elements: circuit.elements.slice(0, 1) };
  assert.ok(spiceCircuitIssues(choices, sourceOnly).some(value => value.includes("needs a model")));
  const scoped = { ...sourceOnly, scope_component_ids: ["V1"], boundary_assumptions: "External resistor loading is explicitly absent." };
  assert.deepEqual(spiceCircuitIssues(choices, scoped), []);
  assert.ok(spiceCircuitIssues(choices, { ...scoped, boundary_assumptions: " " }).length);
  assert.ok(spiceCircuitIssues(choices, { ...circuit, observe_voltage_source_ids: ["R1"] }).some(value => value.includes("voltage sources")));
  board.components[0].fitted = false;
  assert.ok(spiceCircuitIssues(spiceBoardChoices(board), circuit).length);
});

test("model validation rejects nonfinite values, nonpositive passive quantities and invalid pulse periods", () => {
  const { circuit } = fixture();
  assert.ok(spiceElementIssues({ ...circuit.elements[1], model: "resistor", resistance_ohm: 0 }).length);
  assert.ok(spiceElementIssues({ ...circuit.elements[1], model: "capacitor", capacitance_f: Number.NaN }).length);
  const source = { ...circuit.elements[0], model: "voltage_source" as const, waveform_v: { kind: "pulse" as const, initial: 0, pulsed: 5, delay_s: 0, rise_s: 1, fall_s: 1, width_s: 1, period_s: 2 }, ac_magnitude_v: 0, ac_phase_deg: 0 };
  assert.ok(spiceElementIssues(source).some(value => value.includes("period")));
});

function form(values: Record<string, string>): FormData { const data = new FormData(); for (const [key, value] of Object.entries(values)) data.set(key, value); return data; }
test("all analysis inputs preserve SI values and explicit zero while rejecting excessive runs", () => {
  assert.deepEqual(analysisRunFromForm("op", form({})), { analysis: { kind: "op" } });
  assert.deepEqual(analysisRunFromForm("dc", form({ source_component_id: "V1", start: "-5", stop: "5", step: "1" })), { analysis: { kind: "dc", source_component_id: "V1", start: -5, stop: 5, step: 1 } });
  assert.deepEqual(analysisRunFromForm("tran", form({ step_s: "1e-6", start_s: "0", stop_s: "0.01" })), { analysis: { kind: "tran", step_s: 1e-6, start_s: 0, stop_s: .01 } });
  assert.deepEqual(analysisRunFromForm("ac", form({ start_hz: "10", stop_hz: "1000", points_per_decade: "20" })), { analysis: { kind: "ac", start_hz: 10, stop_hz: 1000, points_per_decade: 20 } });
  for (const values of [{ step_s: "0", start_s: "0", stop_s: "1" }, { step_s: "1e-9", start_s: "0", stop_s: "1" }, { step_s: "NaN", start_s: "0", stop_s: "1" }]) assert.throws(() => analysisRunFromForm("tran", form(values)));
  assert.throws(() => analysisRunFromForm("ac", form({ start_hz: "10", stop_hz: "1000", points_per_decade: "1.5" })));
});

function window(values: Partial<WaveformWindow> = {}): WaveformWindow {
  return { job_id: "job", signal_id: "net:out:V", entity_type: "net", id: "out", label: "OUT", unit: "V", representation: "real", axis_unit: "s", axis_scale: "linear", points: [[2, -3], [4, 4], [6, 1]], samples_in_window: 100, downsampled: true, summary: { min: { x: 2, value: -3 }, max: { x: 4, value: 4 }, sample_mean: 2.2, sample_rms: 2.7, first: -3, last: 1, aggregation: "sample-weighted" }, requested_window: [0, 10], ...values };
}
test("chart projection honors requested bounds and preserves full-sample statistics", () => {
  const data = window(), original = structuredClone(data), plot = waveformPlot(data);
  assert.equal(plot.xTicks[0].value, 0); assert.equal(plot.xTicks.at(-1)!.value, 10);
  assert.ok(plot.points[0][0] > plot.left && plot.points.at(-1)![0] < plot.right);
  assert.ok(plot.path.startsWith("M")); assert.deepEqual(data, original);
});
test("log axes, operating points and discontinuous phase do not introduce fictitious samples", () => {
  const log = waveformPlot(window({ axis_unit: "Hz", axis_scale: "log", points: [[1, 1], [10, 2], [100, 3]], requested_window: [1, 100] }));
  assert.ok(Math.abs(log.points[1][0]-(log.left+log.right)/2) < 1e-9);
  assert.equal(waveformPlot(window({ connect_points: false })).path, "");
  const op = waveformPlot(window({ points: [[0, 5]], requested_window: [0, 0] }));
  assert.equal(op.path, ""); assert.equal(op.xTicks.length, 1); assert.equal(op.points[0][0], (op.left+op.right)/2);
  assert.throws(() => waveformPlot(window({ axis_scale: "log", requested_window: [0, 10] })));
  assert.throws(() => waveformPlot(window({ points: [[0, Number.NaN]] })));
});
test("finite extreme chart coordinates do not overflow intermediate subtraction", () => {
  const plot = waveformPlot(window({ points: [[-Number.MAX_VALUE, -Number.MAX_VALUE], [Number.MAX_VALUE, Number.MAX_VALUE]], requested_window: [-Number.MAX_VALUE, Number.MAX_VALUE] }));
  assert.ok(plot.points.flat().every(Number.isFinite));
  assert.ok(plot.xTicks.every(value => Number.isFinite(value.coordinate) && Number.isFinite(value.value)));
  assert.ok(plot.yTicks.every(value => Number.isFinite(value.coordinate) && Number.isFinite(value.value)));
  assert.ok(!plot.path.includes("NaN") && !plot.path.includes("Infinity"));
});
