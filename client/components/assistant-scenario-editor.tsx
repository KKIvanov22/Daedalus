"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import type { OperatingScenarioInput, SavedScenario } from "@/lib/assistant-analysis-contracts";
import { ScenarioReuseHistory } from "./assistant-scenario-reuse-history";
import { assistantApi } from "@/lib/assistant-api";
import type { AssistantContext, AssistantEntityInfo } from "./assistant-panel";
import { clearAssistantRecovery, readAssistantRecovery, removeAssistantRecovery, saveAssistantRecovery, type AssistantRecoveryRecord } from "@/lib/assistant-command-recovery";

type Point = { id: string; label: string; kind: "component" | "trace"; inputs: object };
type Props = { boardId: string; ownerId: string; revision: number; entities: AssistantEntityInfo; prepareContext: () => Promise<AssistantContext>; disabled: boolean };
type Model = "specified_dissipation" | "linear_regulator" | "resistor" | "trace";
type NumericField = { name: string; label: string; min?: number; max?: number };
const fields: Record<Model, NumericField[]> = {
  specified_dissipation: [{ name: "power_w", label: "Dissipation (W)", min: 0 }],
  linear_regulator: [{ name: "input_v", label: "Input voltage (V)", min: 0 }, { name: "output_v", label: "Output voltage (V)", min: 0 }, { name: "output_current_a", label: "Output current (A)", min: 0 }, { name: "ground_current_a", label: "Ground / quiescent current (A)", min: 0 }],
  resistor: [{ name: "resistance_ohm", label: "Resistance (ohm)", min: Number.MIN_VALUE }, { name: "current_a", label: "Current (A)" }],
  trace: [{ name: "current_a", label: "Current (A)" }, { name: "resistivity_ohm_m", label: "Resistivity at conductor temperature (ohm m)", min: Number.MIN_VALUE, max: 1 }, { name: "conductor_temperature_c", label: "Conductor temperature (°C)", min: -273.15 }],
};

export function AssistantScenarioEditor({ boardId, ownerId, revision, entities, prepareContext, disabled }: Props) {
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
  const [formValues, setFormValues] = useState<Record<string, string>>({});
  const [draftRevision, setDraftRevision] = useState(revision);
  const [loadedScope, setLoadedScope] = useState("");
  const [pendingSave, setPendingSave] = useState<AssistantRecoveryRecord | null>(null);
  const [recoveryError, setRecoveryError] = useState("");
  const [pointFormEpoch, setPointFormEpoch] = useState(0);
  const targets = [...entities].filter(([, entity]) => entity.type === (model === "trace" ? "trace" : "component"));
  const recoveryScope = `${ownerId}:${boardId}`;
  const [initialRecoveryRevision] = useState(revision);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      try {
        const records = readAssistantRecovery(window.sessionStorage, ownerId, boardId);
        const draftRecord = records.find(record => record.kind === "scenario" && record.key === "draft");
        if (draftRecord) {
          const value = draftRecord.input as { model?: unknown; thermal?: unknown; points?: unknown; name?: unknown; description?: unknown; form_values?: unknown };
          if (!(value.model === "specified_dissipation" || value.model === "linear_regulator" || value.model === "resistor" || value.model === "trace") || typeof value.thermal !== "boolean" || !Array.isArray(value.points) || typeof value.name !== "string" || typeof value.description !== "string" || !value.form_values || typeof value.form_values !== "object" || Array.isArray(value.form_values) || !Object.values(value.form_values).every(item => typeof item === "string") || draftRecord.revision === null) throw new Error("Saved operating scenario draft is incomplete. Remove it before continuing.");
          setModel(value.model); setThermal(value.thermal); setPoints(value.points as Point[]); setName(value.name); setDescription(value.description); setFormValues(value.form_values as Record<string, string>); setDraftRevision(draftRecord.revision);
        } else setDraftRevision(initialRecoveryRevision);
        const pending = records.find(record => record.kind === "scenario" && record.key === "save") ?? null;
        if (pending && (pending.revision === null || !pending.input || typeof pending.input !== "object")) throw new Error("Saved scenario request is incomplete. Remove it before continuing.");
        setPendingSave(pending);
      } catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to read saved scenario recovery."); }
      finally { setLoadedScope(recoveryScope); }
    }, 0);
    return () => window.clearTimeout(timer);
  }, [ownerId, boardId, recoveryScope, initialRecoveryRevision]);

  useEffect(() => {
    if (loadedScope !== recoveryScope || recoveryError || pendingSave) return;
    const changed = model !== "specified_dissipation" || thermal || points.length > 0 || name.length > 0 || description.length > 0 || Object.keys(formValues).length > 0;
    const timer = window.setTimeout(() => {
      try {
        if (!changed) removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "scenario", "draft");
        else saveAssistantRecovery(window.sessionStorage, ownerId, boardId, { kind: "scenario", key: "draft", request_id: null, revision: draftRevision, input: { model, thermal, points, name, description, form_values: formValues } });
      } catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to save the operating scenario draft."); }
    }, 200);
    return () => window.clearTimeout(timer);
  }, [loadedScope, recoveryScope, recoveryError, pendingSave, model, thermal, points, name, description, formValues, draftRevision, ownerId, boardId]);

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
      setSaved(""); setFormValues({}); setPointFormEpoch(value => value + 1); form.reset();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to add this operating point."); }
  }

  async function save() {
    if (!name.trim() || !points.length || saving || pendingSave || recoveryError) return;
    setSaving(true); setError("");
    try {
      const context = await prepareContext();
      if (context.revision !== draftRevision) throw new Error("This draft is bound to an earlier revision. Review the current board and explicitly bind the draft before saving.");
      const inputs: OperatingScenarioInput = { name: name.trim(), description: description.trim(), components: points.filter(point => point.kind === "component").map(point => point.inputs), traces: points.filter(point => point.kind === "trace").map(point => point.inputs) };
      const records = saveAssistantRecovery(window.sessionStorage, ownerId, boardId, { kind: "scenario", key: "save", request_id: null, revision: context.revision, input: inputs }, { ttlMs: 24 * 60 * 60 * 1000 });
      setPendingSave(records.find(record => record.kind === "scenario" && record.key === "save") ?? null);
      const savedScenario = await assistantApi.saveScenario(boardId, context.revision, inputs);
      removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "scenario", "save"); removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "scenario", "draft"); setPendingSave(null);
      setSaved(`Saved “${name.trim()}” for revision ${context.revision}. Ask the assistant to use this scenario.`);
      setPoints([]); setName(""); setDescription(""); setFormValues({}); setDraftRevision(savedScenario.expected_rev);
      await loadScenarios(context.revision);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to save the scenario."); }
    finally { setSaving(false); }
  }

  async function retrySavedScenario() {
    if (!pendingSave || pendingSave.kind !== "scenario" || pendingSave.revision === null || saving || recoveryError) return;
    setSaving(true); setError("");
    try {
      const inputs = pendingSave.input as OperatingScenarioInput;
      const savedScenario = await assistantApi.saveScenario(boardId, pendingSave.revision, inputs);
      removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "scenario", "save"); removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "scenario", "draft"); setPendingSave(null);
      setSaved(`Recovered “${inputs.name}” for revision ${savedScenario.expected_rev}. Ask the assistant to use this scenario.`);
      setPoints([]); setName(""); setDescription(""); setFormValues({}); setDraftRevision(savedScenario.expected_rev);
      await loadScenarios(savedScenario.expected_rev);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to recover the saved scenario request."); }
    finally { setSaving(false); }
  }

  function discardDraft() {
    if (saving || pendingSave || !window.confirm("Discard this unpublished operating scenario draft from this tab?")) return;
    try { removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "scenario", "draft"); setModel("specified_dissipation"); setThermal(false); setPoints([]); setName(""); setDescription(""); setFormValues({}); setDraftRevision(revision); setSaved(""); setError(""); }
    catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to discard the saved draft."); }
  }

  return <>
    <button type="button" className="pcb-tool" disabled={disabled} onClick={() => { dialog.current?.showModal(); void loadScenarios(); }}>Operating scenarios</button>
    <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-assistant-scenario-dialog" aria-label="Operating scenarios" onCancel={event => { if (saving) event.preventDefault(); }}>
      <button type="button" className="pcb-tool" disabled={saving} onClick={() => dialog.current?.close()}>Close scenarios</button>
      <h2>Operating scenarios</h2><p>Save explicit operating assumptions for this board revision. These values are user supplied; they are not verified ratings or measurements. Saving pending board edits creates a new revision first.</p>
      {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
      {saved ? <p role="status" className="pcb-assistant-notice">{saved}</p> : null}
      {loadedScope !== recoveryScope ? <p role="status">Checking this account’s saved scenario draft…</p> : null}
      {recoveryError ? <div role="alert"><p className="pcb-assistant-error">{recoveryError}</p><button type="button" className="pcb-tool" onClick={() => { try { clearAssistantRecovery(window.sessionStorage, ownerId, boardId); setPendingSave(null); setRecoveryError(""); setLoadedScope(recoveryScope); } catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to clear saved recovery."); } }}>Remove invalid assistant recovery</button></div> : null}
      {pendingSave ? <section className="pcb-assistant-notice" aria-label="Unconfirmed scenario save"><h3>Recover a saved scenario</h3><p>This exact immutable input may already have been saved. Retry it on revision {pendingSave.revision}; identical inputs are deduplicated by the server.</p><details><summary>Review exact saved request inputs</summary><pre>{JSON.stringify(pendingSave.input, null, 2)}</pre></details><button type="button" className="pcb-tool" disabled={saving || Boolean(recoveryError)} onClick={() => void retrySavedScenario()}>{saving ? "Checking saved scenario…" : "Retry saved scenario"}</button><button type="button" className="pcb-tool" disabled={saving} onClick={() => { if (!window.confirm("Forget this local scenario request? If the server saved it, the immutable scenario remains in history.")) return; try { removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "scenario", "save"); setPendingSave(null); } catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to clear saved scenario recovery."); } }}>Forget unresolved save identity</button></section> : null}
      {draftRevision !== revision && loadedScope === recoveryScope && !pendingSave ? <div className="pcb-assistant-notice"><p>This unpublished draft targets revision {draftRevision}; the board is now at revision {revision}. Review its object bindings before rebinding it.</p><button type="button" className="pcb-tool" disabled={saving} onClick={() => { if (window.confirm(`Bind this draft to current revision ${revision}? The server will revalidate all board object references when you save.`)) setDraftRevision(revision); }}>Bind draft to current revision</button></div> : null}
      <p className="pcb-analysis-hint">Unpublished inputs stay in this browser tab for up to seven days. They are scoped to this account and board, and cleared when you sign out or delete the board.</p>
      <details><summary>Saved scenarios for revision {revision}</summary>{loading ? <p role="status">Loading scenarios…</p> : existing.length ? <ul>{existing.map(scenario => <li key={scenario.scenario_id}><button type="button" className="pcb-tool" onClick={() => { void assistantApi.scenario(boardId, revision, scenario.scenario_id).then(row => setInspected(row)).catch(cause => setError(cause instanceof Error ? cause.message : "Unable to inspect scenario.")); }}>Inspect {scenario.name}</button><span> {scenario.component_count} components · {scenario.trace_count} traces</span></li>)}</ul> : <p>No saved scenarios for this revision.</p>}{inspected ? <><pre>{JSON.stringify(inspected.inputs, null, 2)}</pre><ScenarioReuseHistory key={inspected.scenario_id} boardId={boardId} scenarioId={inspected.scenario_id} /></> : null}</details>
      <fieldset disabled={saving || !loadedScope || loadedScope !== recoveryScope || Boolean(pendingSave) || Boolean(recoveryError)}><legend>New scenario</legend>
        <label className="field">Scenario name<input value={name} onChange={event => setName(event.target.value)} maxLength={120} /></label>
        <label className="field">Description<textarea value={description} onChange={event => setDescription(event.target.value)} maxLength={4000} rows={2} /></label>
      </fieldset>
      <form key={`${loadedScope}:${pointFormEpoch}`} onChange={event => { const values: Record<string, string> = {}; for (const [key, value] of new FormData(event.currentTarget).entries()) values[key] = String(value); setFormValues(values); }} onSubmit={addPoint}><fieldset disabled={saving || !loadedScope || loadedScope !== recoveryScope || Boolean(pendingSave) || Boolean(recoveryError)}><legend>Add an operating point</legend>
        <label className="field">Calculation model<select value={model} onChange={event => setModel(event.target.value as Model)}><option value="specified_dissipation">Specified component dissipation</option><option value="linear_regulator">Linear regulator</option><option value="resistor">Resistor</option><option value="trace">Trace resistance and voltage drop</option></select></label>
        <label className="field">Board object<select name="target" required defaultValue={formValues.target ?? ""} key={model}><option value="" disabled>Select {model === "trace" ? "trace" : "component"}</option>{targets.map(([id, entity]) => <option key={id} value={id}>{entity.label}</option>)}</select></label>
        <div className="pcb-assistant-scenario-grid">{fields[model].map(field => <label className="field" key={`${model}:${field.name}`}>{field.label}<input name={field.name} type="number" step="any" min={field.min} max={field.max} defaultValue={formValues[field.name] ?? ""} required /></label>)}</div>
        {model === "trace" ? <label className="field">Copper thickness override (µm, optional; otherwise saved stackup)<input name="copper_thickness_um" type="number" step="0.001" min="0.001" max="100000" defaultValue={formValues.copper_thickness_um ?? ""} /></label> : <><label className="pcb-assistant-consent"><input type="checkbox" checked={thermal} onChange={event => setThermal(event.target.checked)} />Include steady-state thermal estimate</label>{thermal ? <>
          <div className="pcb-assistant-scenario-grid"><label className="field">Ambient temperature (°C)<input name="ambient_c" type="number" step="any" min="-273.15" defaultValue={formValues.ambient_c ?? ""} required /></label><label className="field">Applicable theta-JA (°C/W)<input name="theta_ja_c_per_w" type="number" step="any" min={Number.MIN_VALUE} defaultValue={formValues.theta_ja_c_per_w ?? ""} required /></label><label className="field">Scenario junction threshold (°C, optional)<input name="junction_threshold_c" type="number" step="any" min="-273.15" defaultValue={formValues.junction_threshold_c ?? ""} /></label></div>
          <label className="field">Thermal applicability: board, copper, airflow and enclosure<textarea name="conditions" required maxLength={1000} rows={2} defaultValue={formValues.conditions ?? ""} /></label>
        </> : null}</>}
        <label className="field">Input source and assumptions<textarea name="source_note" required maxLength={1000} rows={2} defaultValue={formValues.source_note ?? ""} /></label>
        <button type="submit" className="pcb-tool" disabled={!targets.length || points.length >= 200}>Add operating point</button>
      </fieldset></form>
      {points.length ? <ul>{points.map(point => <li key={point.id}><strong>{point.label}</strong> · {point.kind}<button type="button" className="pcb-tool" disabled={saving || Boolean(pendingSave) || draftRevision !== revision} onClick={() => setPoints(current => current.filter(row => row.id !== point.id))}>Remove {point.label}</button><details><summary>Review input values</summary><pre>{JSON.stringify(point.inputs, null, 2)}</pre></details></li>)}</ul> : <p>No operating points added.</p>}
      <button type="button" className="pcb-tool" disabled={saving || !name.trim() || !points.length || !loadedScope || loadedScope !== recoveryScope || Boolean(pendingSave) || Boolean(recoveryError) || draftRevision !== revision} onClick={() => void save()}>{saving ? "Saving scenario…" : "Save immutable scenario"}</button>
      <button type="button" className="pcb-tool" disabled={saving || Boolean(pendingSave) || !loadedScope || (!name && !description && !points.length && !Object.keys(formValues).length)} onClick={discardDraft}>Discard unpublished draft</button>
    </dialog>
  </>;
}
