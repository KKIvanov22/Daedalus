import type { CanonicalBoard } from "./contracts.ts";
import type { SpiceCircuit, SpiceElement } from "./assistant-analysis-contracts.ts";

export type SpicePinChoice = { id: string; label: string; netIds: string[]; padCount: number; assignedPadCount: number };
export type SpiceComponentChoice = { id: string; label: string; value: string; fitted: boolean; kind: string; pins: SpicePinChoice[] };
export type SpiceBoardChoices = { components: SpiceComponentChoice[]; componentById: ReadonlyMap<string, SpiceComponentChoice>; nets: { id: string; label: string }[]; netById: ReadonlyMap<string, { id: string; label: string }> };

/** Canonical logical-pin identity stays separate from physical pad identity. */
export function spiceBoardChoices(board: CanonicalBoard): SpiceBoardChoices {
  const definitions = new Map(board.component_definitions.map(row => [row.id, row]));
  const pinsByComponent = new Map<string, Map<string, { nets: Set<string>; pads: number; assigned: number }>>();
  for (const terminal of board.terminals) {
    let pins = pinsByComponent.get(terminal.component_id);
    if (!pins) { pins = new Map(); pinsByComponent.set(terminal.component_id, pins); }
    let pin = pins.get(terminal.pin_id);
    if (!pin) { pin = { nets: new Set(), pads: 0, assigned: 0 }; pins.set(terminal.pin_id, pin); }
    pin.pads++;
    if (terminal.net_id !== null) { pin.nets.add(terminal.net_id); pin.assigned++; }
  }
  const components = board.components.map(row => {
    const definition = definitions.get(row.definition_id);
    return { id: row.id, label: row.reference, value: row.value, fitted: row.fitted !== false, kind: definition?.generic_type ?? "unknown", pins: (definition?.pins ?? []).map(pin => {
      const assigned = pinsByComponent.get(row.id)?.get(pin.id);
      return { id: pin.id, label: `${pin.number}${pin.name ? ` · ${pin.name}` : ""}`, netIds: [...(assigned?.nets ?? [])], padCount: assigned?.pads ?? 0, assignedPadCount: assigned?.assigned ?? 0 };
    }) };
  });
  const nets = board.nets.map(row => ({ id: row.id, label: row.name }));
  return { components, componentById: new Map(components.map(row => [row.id, row])), nets, netById: new Map(nets.map(row => [row.id, row])) };
}

export function modeledNets(board: SpiceBoardChoices, circuit: Pick<SpiceCircuit, "elements">): Set<string> {
  const result = new Set<string>();
  for (const row of circuit.elements) for (const pin of board.componentById.get(row.component_id)?.pins ?? []) if (pin.netIds.length === 1 && board.netById.has(pin.netIds[0])) result.add(pin.netIds[0]);
  return result;
}

export function spiceElementIssues(row: SpiceElement): string[] {
  const issues: string[] = [];
  const si = (value: number, name: string, minimum: "signed" | "nonnegative" | "positive" = "signed") => {
    if (!Number.isFinite(value) || Math.abs(value) > 1e12 || minimum === "nonnegative" && value < 0 || minimum === "positive" && value <= 0) issues.push(`${name} must be finite, within ±1e12, and ${minimum === "positive" ? "positive" : minimum === "nonnegative" ? "nonnegative" : "in SI units"}.`);
  };
  if (row.model === "resistor") si(row.resistance_ohm, "Resistance", "positive");
  else if (row.model === "capacitor") si(row.capacitance_f, "Capacitance", "positive");
  else if (row.model === "inductor") si(row.inductance_h, "Inductance", "positive");
  else {
    const wave = row.model === "voltage_source" ? row.waveform_v : row.waveform_a;
    si(row.model === "voltage_source" ? row.ac_magnitude_v : row.ac_magnitude_a, "AC magnitude", "nonnegative");
    si(row.ac_phase_deg, "AC phase");
    if (wave.kind === "dc") si(wave.value, "DC value");
    else if (wave.kind === "pulse") {
      si(wave.initial, "Initial value"); si(wave.pulsed, "Pulsed value"); si(wave.delay_s, "Pulse delay", "nonnegative");
      for (const [name, value] of [["Rise time", wave.rise_s], ["Fall time", wave.fall_s], ["Pulse width", wave.width_s], ["Period", wave.period_s]] as const) si(value, name, "positive");
      if (wave.rise_s+wave.fall_s+wave.width_s > wave.period_s) issues.push("The period must contain the rise, pulse width and fall.");
    } else {
      si(wave.offset, "Offset"); si(wave.amplitude, "Amplitude", "nonnegative"); si(wave.frequency_hz, "Frequency", "positive");
      si(wave.delay_s, "Sine delay", "nonnegative"); si(wave.damping_per_s, "Damping", "nonnegative"); si(wave.phase_deg, "Phase");
    }
  }
  return issues;
}

/** Review errors block a form submission; the server independently revalidates. */
export function spiceCircuitIssues(board: SpiceBoardChoices, circuit: SpiceCircuit): string[] {
  const issues: string[] = [];
  const fitted = new Set(board.components.filter(row => row.fitted).map(row => row.id));
  const scope = circuit.scope_component_ids === null ? fitted : new Set(circuit.scope_component_ids);
  if (circuit.scope_component_ids !== null && (!scope.size || scope.size > 2000 || scope.size !== circuit.scope_component_ids.length || !circuit.boundary_assumptions?.trim())) issues.push("A subcircuit needs 1–2000 unique devices and explicit boundary/loading assumptions.");
  if ([...scope].some(id => !fitted.has(id))) issues.push("The scope contains a missing or unfitted component.");
  const bound = [...circuit.elements, ...circuit.excluded_devices].map(row => row.component_id);
  const boundSet = new Set(bound);
  if (bound.length !== boundSet.size) issues.push("Each device must have one model or one explicit exclusion.");
  const missing = [...scope].filter(id => !boundSet.has(id));
  if (missing.length) issues.push(`${missing.length} device${missing.length === 1 ? " needs" : "s need"} a model or an explicit exclusion.`);
  if (bound.some(id => !scope.has(id))) issues.push("Model bindings contain a device outside the selected scope.");
  if (!circuit.elements.length || circuit.elements.length > 2000 || circuit.excluded_devices.length > 2000) issues.push("Choose 1–2000 models and at most 2000 exclusions.");
  let excitation = false;
  for (const row of circuit.elements) {
    issues.push(...spiceElementIssues(row));
    const component = board.componentById.get(row.component_id);
    if (!component) continue;
    const pins = component.pins;
    if (pins.length !== 2 || row.positive_pin_id === row.negative_pin_id || !pins.some(pin => pin.id === row.positive_pin_id) || !pins.some(pin => pin.id === row.negative_pin_id)) issues.push(`${component.label}: select both distinct canonical logical pins for the primitive.`);
    if (pins.some(pin => pin.netIds.length !== 1 || !board.netById.has(pin.netIds[0])) || pins.length === 2 && pins[0].netIds[0] === pins[1].netIds[0]) issues.push(`${component.label}: both pins must resolve to distinct, unambiguous board nets.`);
    if (!row.source_note.trim() || row.source_note.trim().length > 1000) issues.push(`${component.label}: describe the model source and assumptions in 1–1000 characters.`);
    if (row.model === "voltage_source" || row.model === "current_source") excitation = true;
  }
  if (!excitation) issues.push("Define an independent voltage or current excitation source.");
  for (const row of circuit.excluded_devices) if (!row.reason.trim() || row.reason.trim().length > 1000) issues.push("Every excluded device requires an explicit reason in 1–1000 characters.");
  const nets = modeledNets(board, circuit);
  if (!nets.has(circuit.reference_net_id)) issues.push("Select the circuit reference from the modeled nets.");
  if (!circuit.observe_net_ids.length && !circuit.observe_voltage_source_ids.length) issues.push("Choose at least one voltage or source-current observation.");
  if (circuit.observe_net_ids.length > 32 || new Set(circuit.observe_net_ids).size !== circuit.observe_net_ids.length || circuit.observe_net_ids.some(id => !nets.has(id) || id === circuit.reference_net_id)) issues.push("Choose at most 32 unique modeled voltage nets, excluding the reference.");
  const sources = new Set(circuit.elements.filter(row => row.model === "voltage_source").map(row => row.component_id));
  if (circuit.observe_voltage_source_ids.length > 32 || new Set(circuit.observe_voltage_source_ids).size !== circuit.observe_voltage_source_ids.length || circuit.observe_voltage_source_ids.some(id => !sources.has(id))) issues.push("Current observations require up to 32 unique modeled voltage sources.");
  return issues;
}
