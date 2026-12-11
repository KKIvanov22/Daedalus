"use client";

import { useDeferredValue, useState, type FormEvent } from "react";
import type { SpiceElement, SpiceWave } from "@/lib/assistant-analysis-contracts";
import { spiceElementIssues, type SpiceBoardChoices } from "@/lib/assistant-spice-board";
import { AnalysisQuantity, formNumber } from "./assistant-analysis-fields";

type Kind = SpiceElement["model"];
export type SpicePrimitiveDraft = { component_id: string; kind: Kind; wave: SpiceWave["kind"]; fields: Record<string, string> };
const names: Record<Kind, string> = { resistor: "Ideal resistor", capacitor: "Ideal capacitor", inductor: "Ideal inductor", voltage_source: "Independent voltage source", current_source: "Independent current source" };

function WaveFields({ kind, unit, initial, fields }: { kind: SpiceWave["kind"]; unit: "V" | "A"; initial?: SpiceWave; fields: Record<string, string> }) {
  const field = (name: string, fallback?: number) => fields[name] ?? fallback;
  if (kind === "dc") return <AnalysisQuantity name="value" label={`DC value (${unit})`} value={field("value", initial?.kind === "dc" ? initial.value : undefined)} min={-1e12} />;
  if (kind === "pulse") {
    const value = initial?.kind === "pulse" ? initial : undefined;
    return <><AnalysisQuantity name="initial" label={`Initial value (${unit})`} value={field("initial", value?.initial)} min={-1e12} /><AnalysisQuantity name="pulsed" label={`Pulsed value (${unit})`} value={field("pulsed", value?.pulsed)} min={-1e12} />
      <AnalysisQuantity name="delay_s" label="Pulse delay (s)" value={field("delay_s", value?.delay_s ?? 0)} min={0} /><AnalysisQuantity name="rise_s" label="Rise time (s)" value={field("rise_s", value?.rise_s)} min={Number.MIN_VALUE} /><AnalysisQuantity name="fall_s" label="Fall time (s)" value={field("fall_s", value?.fall_s)} min={Number.MIN_VALUE} />
      <AnalysisQuantity name="width_s" label="Flat pulse width (s)" value={field("width_s", value?.width_s)} min={Number.MIN_VALUE} /><AnalysisQuantity name="period_s" label="Pulse period (s)" value={field("period_s", value?.period_s)} min={Number.MIN_VALUE} /><p>The period must contain the rise, flat width and fall.</p></>;
  }
  const value = initial?.kind === "sine" ? initial : undefined;
  return <><AnalysisQuantity name="offset" label={`Offset (${unit})`} value={field("offset", value?.offset ?? 0)} min={-1e12} /><AnalysisQuantity name="amplitude" label={`Sine amplitude (${unit})`} value={field("amplitude", value?.amplitude)} min={0} /><AnalysisQuantity name="frequency_hz" label="Frequency (Hz)" value={field("frequency_hz", value?.frequency_hz)} min={Number.MIN_VALUE} />
    <AnalysisQuantity name="delay_s" label="Sine delay (s)" value={field("delay_s", value?.delay_s ?? 0)} min={0} /><AnalysisQuantity name="damping_per_s" label="Damping (1/s)" value={field("damping_per_s", value?.damping_per_s ?? 0)} min={0} /><AnalysisQuantity name="phase_deg" label="Sine phase (degrees)" value={field("phase_deg", value?.phase_deg ?? 0)} min={-1e12} /></>;
}

function readWave(data: FormData, kind: SpiceWave["kind"]): SpiceWave {
  const number = (key: string) => formNumber(data, key);
  if (kind === "dc") return { kind, value: number("value") };
  if (kind === "pulse") return { kind, initial: number("initial"), pulsed: number("pulsed"), delay_s: number("delay_s"), rise_s: number("rise_s"), fall_s: number("fall_s"), width_s: number("width_s"), period_s: number("period_s") };
  return { kind, offset: number("offset"), amplitude: number("amplitude"), frequency_hz: number("frequency_hz"), delay_s: number("delay_s"), damping_per_s: number("damping_per_s"), phase_deg: number("phase_deg") };
}

export function SpicePrimitiveForm({ board, eligible, initial, initialDraft, disabled, onSave, onCancel, onDraftChange }: { board: SpiceBoardChoices; eligible: ReadonlySet<string>; initial: SpiceElement | null; initialDraft?: SpicePrimitiveDraft | null; disabled: boolean; onSave: (value: SpiceElement) => void; onCancel: () => void; onDraftChange?: (draft: SpicePrimitiveDraft) => void }) {
  const [componentId, setComponentId] = useState(initialDraft?.component_id ?? initial?.component_id ?? "");
  const [kind, setKind] = useState<Kind>(initialDraft?.kind ?? initial?.model ?? "resistor");
  const initialWave = initial?.model === "voltage_source" ? initial.waveform_v : initial?.model === "current_source" ? initial.waveform_a : undefined;
  const [wave, setWave] = useState<SpiceWave["kind"]>(initialDraft?.wave ?? initialWave?.kind ?? "dc");
  const [fields, setFields] = useState<Record<string, string>>(initialDraft?.fields ?? {});
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const deferred = useDeferredValue(query.trim().toLowerCase());
  const matches = board.components.filter(row => row.fitted && eligible.has(row.id) && (row.label.toLowerCase().includes(deferred) || row.id === deferred));
  const visible = matches.slice(0, 50);
  const component = board.componentById.get(componentId);
  if (component && !visible.some(row => row.id === component.id)) visible.unshift(component);
  const same = initial?.component_id === componentId && initial.model === kind ? initial : null;
  const source = same?.model === "voltage_source" || same?.model === "current_source" ? same : null;
  const isSource = kind === "voltage_source" || kind === "current_source";

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError("");
    try {
      if (!component || !component.fitted || !eligible.has(componentId) || component.pins.length !== 2) throw new Error("This primitive requires an in-scope fitted component with exactly two logical pins.");
      const data = new FormData(event.currentTarget);
      const positive = String(data.get("positive_pin") ?? "");
      const negative = component.pins.find(pin => pin.id !== positive)?.id;
      if (!component.pins.some(pin => pin.id === positive) || !negative) throw new Error("Choose the positive logical pin explicitly.");
      if (component.pins.some(pin => pin.netIds.length !== 1 || !board.netById.has(pin.netIds[0])) || component.pins[0].netIds[0] === component.pins[1].netIds[0]) throw new Error("Assign both logical pins to distinct, unambiguous board nets before modeling this component.");
      const base = { component_id: componentId, positive_pin_id: positive, negative_pin_id: negative, source_note: String(data.get("source_note") ?? "").trim() };
      if (!base.source_note || base.source_note.length > 1000) throw new Error("Describe the input source and assumptions in 1–1000 characters.");
      let row: SpiceElement;
      if (kind === "resistor") row = { ...base, model: kind, resistance_ohm: formNumber(data, "resistance_ohm") };
      else if (kind === "capacitor") row = { ...base, model: kind, capacitance_f: formNumber(data, "capacitance_f") };
      else if (kind === "inductor") row = { ...base, model: kind, inductance_h: formNumber(data, "inductance_h") };
      else if (kind === "voltage_source") row = { ...base, model: kind, waveform_v: readWave(data, wave), ac_magnitude_v: formNumber(data, "ac_magnitude"), ac_phase_deg: formNumber(data, "ac_phase_deg") };
      else row = { ...base, model: kind, waveform_a: readWave(data, wave), ac_magnitude_a: formNumber(data, "ac_magnitude"), ac_phase_deg: formNumber(data, "ac_phase_deg") };
      const issues = spiceElementIssues(row);
      if (issues.length) throw new Error(issues[0]);
      onSave(row); setComponentId("");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to add the model."); }
  }

  return <form onChange={event => { const data = new FormData(event.currentTarget), next: Record<string, string> = {}; for (const [key, value] of data.entries()) next[key] = String(value); const merged = { ...fields, ...next }; setFields(merged); onDraftChange?.({ component_id: String(data.get("component_id") ?? componentId), kind: String(data.get("model") ?? kind) as Kind, wave: String(data.get("wave") ?? wave) as SpiceWave["kind"], fields: merged }); }} onSubmit={submit} className="pcb-analysis-model-form"><fieldset disabled={disabled}><legend>{initial ? "Edit model binding" : "Add model binding"}</legend>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    <label className="field">Search model devices<input type="search" value={query} onChange={event => setQuery(event.target.value)} /></label>
    <label className="field">Modeled device<select name="component_id" value={componentId} onChange={event => { setComponentId(event.target.value); setError(""); }} required><option value="">Choose a fitted device</option>{visible.map(row => <option key={row.id} value={row.id}>{row.label} · {row.kind}{row.value ? ` · ${row.value}` : ""}</option>)}</select></label>
    {matches.length > 50 ? <p>Showing 50 of {matches.length} matches. Refine the search to find other devices.</p> : null}
    <label className="field">Primitive model<select name="model" value={kind} onChange={event => setKind(event.target.value as Kind)}>{Object.entries(names).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
    {component && component.pins.length !== 2 ? <p className="pcb-assistant-notice">{component.label} has {component.pins.length} logical pins. Additional device-model support is required to simulate this device; a two-terminal primitive cannot cover it.</p> : null}
    <div key={`${componentId}:${kind}`} className="pcb-analysis-model-values">
      <label className="field">Positive logical pin<select name="positive_pin" required defaultValue={fields.positive_pin ?? same?.positive_pin_id ?? ""}><option value="">Choose the positive pin</option>{component?.pins.map(pin => <option key={pin.id} value={pin.id}>{pin.label} → {pin.netIds.length === 1 ? board.netById.get(pin.netIds[0])?.label ?? "Missing net" : pin.netIds.length ? "Ambiguous nets" : "Unassigned"}</option>)}</select></label>
      {component ? <ul className="pcb-analysis-pin-map">{component.pins.map(pin => <li key={pin.id}>{pin.label} · {pin.padCount} physical pad{pin.padCount === 1 ? "" : "s"} · {pin.netIds.map(id => board.netById.get(id)?.label ?? "Missing net").join(", ") || "No assigned net"}</li>)}</ul> : null}
      <p>The other logical pin is the negative terminal. Positive source current enters the selected positive pin. Model choices and values are explicit, unverified assumptions.</p>
      {kind === "resistor" ? <AnalysisQuantity name="resistance_ohm" label="Model resistance (ohm)" value={fields.resistance_ohm ?? (same?.model === "resistor" ? same.resistance_ohm : undefined)} min={Number.MIN_VALUE} /> : kind === "capacitor" ? <AnalysisQuantity name="capacitance_f" label="Model capacitance (F)" value={fields.capacitance_f ?? (same?.model === "capacitor" ? same.capacitance_f : undefined)} min={Number.MIN_VALUE} /> : kind === "inductor" ? <AnalysisQuantity name="inductance_h" label="Model inductance (H)" value={fields.inductance_h ?? (same?.model === "inductor" ? same.inductance_h : undefined)} min={Number.MIN_VALUE} /> : null}
      {isSource ? <><label className="field">Source waveform<select name="wave" value={wave} onChange={event => setWave(event.target.value as SpiceWave["kind"])}><option value="dc">DC</option><option value="pulse">Pulse</option><option value="sine">Sine</option></select></label><div className="pcb-assistant-scenario-grid" key={wave}><WaveFields kind={wave} unit={kind === "voltage_source" ? "V" : "A"} initial={same ? initialWave : undefined} fields={fields} /></div>
        <div className="pcb-assistant-scenario-grid"><AnalysisQuantity name="ac_magnitude" label={`AC small-signal magnitude (${kind === "voltage_source" ? "V" : "A"}; 0 disables)`} value={fields.ac_magnitude ?? (source?.model === "voltage_source" ? source.ac_magnitude_v : source?.model === "current_source" ? source.ac_magnitude_a : 0)} min={0} /><AnalysisQuantity name="ac_phase_deg" label="AC phase (degrees)" value={fields.ac_phase_deg ?? source?.ac_phase_deg ?? 0} min={-1e12} /></div></> : null}
      <label className="field">Model source and assumptions<textarea name="source_note" required maxLength={1000} rows={2} defaultValue={fields.source_note ?? same?.source_note ?? ""} /></label>
    </div>
    <div className="pcb-assistant-controls"><button type="submit" className="pcb-tool" disabled={!component || component.pins.length !== 2}>{initial ? "Save model binding" : "Add model binding"}</button>{initial ? <button type="button" className="pcb-tool" onClick={onCancel}>Cancel model edit</button> : null}</div>
  </fieldset></form>;
}
