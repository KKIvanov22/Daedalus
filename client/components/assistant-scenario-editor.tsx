"use client";

import { useRef, useState, type FormEvent } from "react";
import type { SavedScenario } from "@/lib/assistant-analysis-contracts";
import { ScenarioReuseHistory } from "./assistant-scenario-reuse-history";
import { assistantApi } from "@/lib/assistant-api";
import type { AssistantContext, AssistantEntityInfo } from "./assistant-panel";

type Point = { id: string; label: string; kind: "component" | "trace"; inputs: object };
type Props = { boardId: string; revision: number; entities: AssistantEntityInfo; prepareContext: () => Promise<AssistantContext>; disabled: boolean };
type Model = "specified_dissipation" | "linear_regulator" | "resistor" | "trace";
type NumericField = { name: string; label: string; min?: number; max?: number };
const fields: Record<Model, NumericField[]> = {
  specified_dissipation: [{ name: "power_w", label: "Dissipation (W)", min: 0 }],
  linear_regulator: [{ name: "input_v", label: "Input voltage (V)", min: 0 }, { name: "output_v", label: "Output voltage (V)", min: 0 }, { name: "output_current_a", label: "Output current (A)", min: 0 }, { name: "ground_current_a", label: "Ground / quiescent current (A)", min: 0 }],
  resistor: [{ name: "resistance_ohm", label: "Resistance (ohm)", min: Number.MIN_VALUE }, { name: "current_a", label: "Current (A)" }],
  trace: [{ name: "current_a", label: "Current (A)" }, { name: "resistivity_ohm_m", label: "Resistivity at conductor temperature (ohm m)", min: Number.MIN_VALUE, max: 1 }, { name: "conductor_temperature_c", label: "Conductor temperature (°C)", min: -273.15 }],
};

export function AssistantScenarioEditor({ boardId, revision, entities, prepareContext, disabled }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [model, setModel] = useState<Model>("specified_dissipation");
  const [thermal, setThermal] = useState(false);
  const [points, setPoints] = useState<Point[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [existing, setExisting] = useState<{ scenario_id: string; name: string; component_count: number; trace_count: number }[]>([]);
  const [inspected, setInspected] = useState<SavedScenario | null>(null);
  const [loading, setLoading] = useState(false);
  const targets = [...entities].filter(([, entity]) => entity.type === (model === "trace" ? "trace" : "component"));

  async function loadScenarios(currentRevision = revision) {
    setLoading(true); setInspected(null);
    try { setExisting((await assistantApi.scenarios(boardId, currentRevision)).data.scenarios); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to load saved scenarios."); }
    finally { setLoading(false); }
  }

  function addPoint(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError("");
    const form = event.currentTarget;
    const data = new FormData(form);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const number = (key: string) => {
      const value = Number(text(key));
      if (!text(key) || !Number.isFinite(value)) throw new Error("Enter a finite value for each required quantity.");
      return value;
    };
    try {
      const id = text("target");
      const entity = entities.get(id);
      if (!entity || !targets.some(([key]) => key === id)) throw new Error("Select an object on this board.");
      const power = Object.fromEntries(fields[model].map(field => [field.name, number(field.name)]));
      if (model === "linear_regulator" && power.input_v < power.output_v) throw new Error("Input voltage must be at least the output voltage for this model.");
      let inputs: object;
      if (model === "trace") {
        const thickness = text("copper_thickness_um") ? number("copper_thickness_um") * 1000 : null;
        if (thickness !== null && (!Number.isSafeInteger(thickness) || thickness <= 0)) throw new Error("Copper thickness must resolve to positive whole nanometers.");
        inputs = { trace_id: id, ...power, copper_thickness_nm: thickness, source_note: text("source_note") };
      } else {
        inputs = { component_id: id, power: { model, ...power }, source_note: text("source_note"), thermal: thermal ? {
          ambient_c: number("ambient_c"), theta_ja_c_per_w: number("theta_ja_c_per_w"),
          junction_threshold_c: text("junction_threshold_c") ? number("junction_threshold_c") : null, conditions: text("conditions"),
        } : null };
      }
      setPoints(current => [...current.filter(point => point.id !== id), { id, label: entity.label, kind: model === "trace" ? "trace" : "component", inputs }]);
      setSaved(""); form.reset();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to add this operating point."); }
  }

  async function save() {
    if (!name.trim() || !points.length || saving) return;
    setSaving(true); setError("");
    try {
      const context = await prepareContext();
      await assistantApi.saveScenario(boardId, context.revision, { name: name.trim(), description: description.trim(), components: points.filter(point => point.kind === "component").map(point => point.inputs), traces: points.filter(point => point.kind === "trace").map(point => point.inputs) });
      setSaved(`Saved “${name.trim()}” for revision ${context.revision}. Ask the assistant to use this scenario.`);
      setPoints([]); setName(""); setDescription("");
      await loadScenarios(context.revision);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to save the scenario."); }
    finally { setSaving(false); }
  }

  return <>
    <button type="button" className="pcb-tool" disabled={disabled} onClick={() => { dialog.current?.showModal(); void loadScenarios(); }}>Operating scenarios</button>
    <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-assistant-scenario-dialog" aria-label="Operating scenarios" onCancel={event => { if (saving) event.preventDefault(); }}>
      <button type="button" className="pcb-tool" disabled={saving} onClick={() => dialog.current?.close()}>Close scenarios</button>
      <h2>Operating scenarios</h2><p>Save explicit operating assumptions for this board revision. These values are user supplied; they are not verified ratings or measurements. Saving pending board edits creates a new revision first.</p>
      {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
      {saved ? <p role="status" className="pcb-assistant-notice">{saved}</p> : null}
      <details><summary>Saved scenarios for revision {revision}</summary>{loading ? <p role="status">Loading scenarios…</p> : existing.length ? <ul>{existing.map(scenario => <li key={scenario.scenario_id}><button type="button" className="pcb-tool" onClick={() => { void assistantApi.scenario(boardId, revision, scenario.scenario_id).then(row => setInspected(row)).catch(cause => setError(cause instanceof Error ? cause.message : "Unable to inspect scenario.")); }}>Inspect {scenario.name}</button><span> {scenario.component_count} components · {scenario.trace_count} traces</span></li>)}</ul> : <p>No saved scenarios for this revision.</p>}{inspected ? <><pre>{JSON.stringify(inspected.inputs, null, 2)}</pre><ScenarioReuseHistory key={inspected.scenario_id} boardId={boardId} scenarioId={inspected.scenario_id} /></> : null}</details>
      <fieldset disabled={saving}><legend>New scenario</legend>
        <label className="field">Scenario name<input value={name} onChange={event => setName(event.target.value)} maxLength={120} /></label>
        <label className="field">Description<textarea value={description} onChange={event => setDescription(event.target.value)} maxLength={4000} rows={2} /></label>
      </fieldset>
      <form onSubmit={addPoint}><fieldset disabled={saving}><legend>Add an operating point</legend>
        <label className="field">Calculation model<select value={model} onChange={event => setModel(event.target.value as Model)}><option value="specified_dissipation">Specified component dissipation</option><option value="linear_regulator">Linear regulator</option><option value="resistor">Resistor</option><option value="trace">Trace resistance and voltage drop</option></select></label>
        <label className="field">Board object<select name="target" required defaultValue="" key={model}><option value="" disabled>Select {model === "trace" ? "trace" : "component"}</option>{targets.map(([id, entity]) => <option key={id} value={id}>{entity.label}</option>)}</select></label>
        <div className="pcb-assistant-scenario-grid">{fields[model].map(field => <label className="field" key={`${model}:${field.name}`}>{field.label}<input name={field.name} type="number" step="any" min={field.min} max={field.max} required /></label>)}</div>
        {model === "trace" ? <label className="field">Copper thickness override (µm, optional; otherwise saved stackup)<input name="copper_thickness_um" type="number" step="0.001" min="0.001" max="100000" /></label> : <><label className="pcb-assistant-consent"><input type="checkbox" checked={thermal} onChange={event => setThermal(event.target.checked)} />Include steady-state thermal estimate</label>{thermal ? <>
          <div className="pcb-assistant-scenario-grid"><label className="field">Ambient temperature (°C)<input name="ambient_c" type="number" step="any" min="-273.15" required /></label><label className="field">Applicable theta-JA (°C/W)<input name="theta_ja_c_per_w" type="number" step="any" min={Number.MIN_VALUE} required /></label><label className="field">Scenario junction threshold (°C, optional)<input name="junction_threshold_c" type="number" step="any" min="-273.15" /></label></div>
          <label className="field">Thermal applicability: board, copper, airflow and enclosure<textarea name="conditions" required maxLength={1000} rows={2} /></label>
        </> : null}</>}
        <label className="field">Input source and assumptions<textarea name="source_note" required maxLength={1000} rows={2} /></label>
        <button type="submit" className="pcb-tool" disabled={!targets.length || points.length >= 200}>Add operating point</button>
      </fieldset></form>
      {points.length ? <ul>{points.map(point => <li key={point.id}><strong>{point.label}</strong> · {point.kind}<button type="button" className="pcb-tool" disabled={saving} onClick={() => setPoints(current => current.filter(row => row.id !== point.id))}>Remove {point.label}</button><details><summary>Review input values</summary><pre>{JSON.stringify(point.inputs, null, 2)}</pre></details></li>)}</ul> : <p>No operating points added.</p>}
      <button type="button" className="pcb-tool" disabled={saving || !name.trim() || !points.length} onClick={() => void save()}>{saving ? "Saving scenario…" : "Save immutable scenario"}</button>
    </dialog>
  </>;
}
