"use client";

import { useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { assistantApi } from "@/lib/assistant-api";
import type { CreatedScenario, OperatingScenarioInput, ScenarioSummary, SpiceCircuit, SpiceElement } from "@/lib/assistant-analysis-contracts";
import { modeledNets, spiceCircuitIssues, type SpiceBoardChoices } from "@/lib/assistant-spice-board";
import type { AssistantContext } from "./assistant-panel";
import { AnalysisEntityPicker } from "./assistant-analysis-fields";
import { modelQuantities } from "@/lib/assistant-spice-display";
import { SpicePrimitiveForm } from "./assistant-spice-primitive-form";
import type { SpicePrimitiveDraft } from "./assistant-spice-primitive-form";
import { clearAssistantRecovery, readAssistantRecovery, removeAssistantRecovery, saveAssistantRecovery, type AssistantRecoveryRecord } from "@/lib/assistant-command-recovery";

const emptyCircuit = (): SpiceCircuit => ({ schema_version: "spice/1", elements: [], excluded_devices: [], reference_net_id: "", observe_net_ids: [], observe_voltage_source_ids: [], scope_component_ids: null, boundary_assumptions: null });
type Draft = { name: string; description: string; circuit: SpiceCircuit; operating: Pick<OperatingScenarioInput, "components" | "traces">; entry: SpicePrimitiveDraft | null; version: number };
type Props = { boardId: string; ownerId: string; revision: number; initialRevision: number; board: SpiceBoardChoices; open: boolean; disabled: boolean; dirty: boolean; selected: string[]; prepareContext: () => Promise<AssistantContext>; onClose: () => void; onSaved: (scenario: CreatedScenario) => void };
const isRecord = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === "object" && !Array.isArray(value));
const isBoundedId = (value: unknown): value is string => typeof value === "string" && value.length > 0 && value.length <= 160;
const isWave = (value: unknown): value is Record<string, unknown> => {
  if (!isRecord(value)) return false;
  const fields: Record<string, string[]> = { dc: ["value"], pulse: ["initial", "pulsed", "delay_s", "rise_s", "fall_s", "width_s", "period_s"], sine: ["offset", "amplitude", "frequency_hz", "delay_s", "damping_per_s", "phase_deg"] };
  const required = fields[String(value.kind)];
  return Boolean(required && required.every(key => typeof value[key] === "number" && Number.isFinite(value[key])));
};
function isSpiceElement(value: unknown): value is SpiceElement {
  if (!isRecord(value) || !isBoundedId(value.component_id) || !isBoundedId(value.positive_pin_id) || !isBoundedId(value.negative_pin_id) || typeof value.source_note !== "string") return false;
  if (value.model === "resistor") return typeof value.resistance_ohm === "number" && Number.isFinite(value.resistance_ohm);
  if (value.model === "capacitor") return typeof value.capacitance_f === "number" && Number.isFinite(value.capacitance_f);
  if (value.model === "inductor") return typeof value.inductance_h === "number" && Number.isFinite(value.inductance_h);
  if (value.model === "voltage_source") return isWave(value.waveform_v) && typeof value.ac_magnitude_v === "number" && Number.isFinite(value.ac_magnitude_v) && typeof value.ac_phase_deg === "number" && Number.isFinite(value.ac_phase_deg);
  if (value.model === "current_source") return isWave(value.waveform_a) && typeof value.ac_magnitude_a === "number" && Number.isFinite(value.ac_magnitude_a) && typeof value.ac_phase_deg === "number" && Number.isFinite(value.ac_phase_deg);
  return false;
}
function isSpiceCircuit(value: unknown): value is SpiceCircuit {
  return isRecord(value) && (value.schema_version === undefined || value.schema_version === "spice/1") && (value.reference_net_id === "" || isBoundedId(value.reference_net_id)) &&
    Array.isArray(value.elements) && value.elements.length <= 2000 && value.elements.every(isSpiceElement) &&
    Array.isArray(value.excluded_devices) && value.excluded_devices.length <= 2000 && value.excluded_devices.every(row => isRecord(row) && isBoundedId(row.component_id) && typeof row.reason === "string") &&
    Array.isArray(value.observe_net_ids) && value.observe_net_ids.length <= 32 && value.observe_net_ids.every(isBoundedId) &&
    Array.isArray(value.observe_voltage_source_ids) && value.observe_voltage_source_ids.length <= 32 && value.observe_voltage_source_ids.every(isBoundedId) &&
    (value.scope_component_ids === null || Array.isArray(value.scope_component_ids) && value.scope_component_ids.length <= 2000 && value.scope_component_ids.every(isBoundedId)) &&
    (value.boundary_assumptions === null || typeof value.boundary_assumptions === "string");
}
function isPrimitiveDraft(value: unknown): value is SpicePrimitiveDraft {
  return isRecord(value) && isBoundedId(value.component_id) && ["resistor", "capacitor", "inductor", "voltage_source", "current_source"].includes(String(value.kind)) && ["dc", "pulse", "sine"].includes(String(value.wave)) &&
    isRecord(value.fields) && Object.keys(value.fields).length <= 32 && Object.values(value.fields).every(field => typeof field === "string" && field.length <= 4096);
}

export function AssistantSpiceScenarioEditor({ boardId, ownerId, revision, initialRevision, board, open, disabled, dirty, selected, prepareContext, onClose, onSaved }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState<Draft>(() => ({ name: "", description: "", circuit: emptyCircuit(), operating: {}, entry: null, version: 0 }));
  const [draftRevision, setDraftRevision] = useState(initialRevision);
  const [existing, setExisting] = useState<ScenarioSummary[]>([]);
  const [editing, setEditing] = useState<SpiceElement | null>(null);
  const [modelPage, setModelPage] = useState(0);
  const [excludedPage, setExcludedPage] = useState(0);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [excludeSearch, setExcludeSearch] = useState("");
  const exclusionQuery = useDeferredValue(excludeSearch.trim().toLowerCase());
  const [error, setError] = useState("");
  const [saved, setSaved] = useState<{ value: CreatedScenario; version: number } | null>(null);
  const [loadedScope, setLoadedScope] = useState("");
  const [entryFormEpoch, setEntryFormEpoch] = useState(0);
  const [pendingSave, setPendingSave] = useState<AssistantRecoveryRecord | null>(null);
  const [recoveryError, setRecoveryError] = useState("");
  const [initialRecoveryRevision] = useState(initialRevision);
  const circuit = draft.circuit;
  const fitted = useMemo(() => board.components.filter(row => row.fitted), [board]);
  const eligible = useMemo(() => circuit.scope_component_ids === null ? new Set(fitted.map(row => row.id)) : new Set(circuit.scope_component_ids), [circuit.scope_component_ids, fitted]);
  const observedChoices = useMemo(() => { const nets = modeledNets(board, circuit); return board.nets.filter(row => nets.has(row.id)); }, [board, circuit]);
  const issues = useMemo(() => spiceCircuitIssues(board, circuit), [board, circuit]);
  const stale = draftRevision !== revision || dirty;
  const recoveryScope = `${ownerId}:${boardId}`;
  const locked = busy || disabled || stale || Boolean(pendingSave) || Boolean(recoveryError) || loadedScope !== recoveryScope;
  const selectedFitted = [...new Set(selected)].filter(id => board.componentById.get(id)?.fitted);
  const modelIds = new Set(circuit.elements.map(row => row.component_id));
  const exclusionChoices = fitted.filter(row => eligible.has(row.id) && !modelIds.has(row.id) && (row.label.toLowerCase().includes(exclusionQuery) || row.id === exclusionQuery));

  function closeDialog() {
    const element = dialog.current;
    if (!element?.open || busy) return;
    if (loadedScope === recoveryScope && !recoveryError) {
      try {
        const changed = draft.version > 0 || Boolean(editing) || Boolean(draft.entry);
        if (changed) saveAssistantRecovery(window.sessionStorage, ownerId, boardId, { kind: "spice_scenario", key: "draft", request_id: null, revision: draftRevision, input: { draft, draft_revision: draftRevision, editing } });
        else removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "spice_scenario", "draft");
      } catch (cause) {
        setRecoveryError(cause instanceof Error ? cause.message : "Unable to save the SPICE scenario draft before closing.");
        return;
      }
    }
    element.close();
    onClose();
  }

  useLayoutEffect(() => {
    const element = dialog.current;
    return () => { if (element?.open) element.close(); };
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      try {
        const records = readAssistantRecovery(window.sessionStorage, ownerId, boardId);
        const savedDraft = records.find(record => record.kind === "spice_scenario" && record.key === "draft");
        if (savedDraft) {
          const value = savedDraft.input as { draft?: unknown; draft_revision?: unknown; editing?: unknown };
          if (!value.draft || typeof value.draft !== "object" || !Number.isSafeInteger(value.draft_revision) || (value.draft_revision as number) < 1) throw new Error("Saved SPICE scenario draft is incomplete. Remove it before continuing.");
          const recovered = value.draft as Draft;
          const operating = recovered.operating as unknown;
          if (typeof recovered.name !== "string" || recovered.name.length > 120 || typeof recovered.description !== "string" || recovered.description.length > 4000 || !isSpiceCircuit(recovered.circuit) || !isRecord(operating) ||
            !(operating.components === undefined || Array.isArray(operating.components) && operating.components.length <= 5000 && operating.components.every(isRecord)) ||
            !(operating.traces === undefined || Array.isArray(operating.traces) && operating.traces.length <= 5000 && operating.traces.every(isRecord)) ||
            !(recovered.entry === null || isPrimitiveDraft(recovered.entry)) || !Number.isSafeInteger(recovered.version) || recovered.version < 0) throw new Error("Saved SPICE scenario draft has unsupported data. Remove it before continuing.");
          if (!(value.editing === null || isSpiceElement(value.editing))) throw new Error("Saved model edit is incomplete. Remove it before continuing.");
          setDraft(recovered); setDraftRevision(value.draft_revision as number); setEditing(value.editing as SpiceElement | null); setEntryFormEpoch(epoch => epoch + 1);
        } else setDraftRevision(initialRecoveryRevision);
        const pending = records.find(record => record.kind === "spice_scenario" && record.key === "save") ?? null;
        if (pending && (pending.revision === null || !pending.input || typeof pending.input !== "object")) throw new Error("Saved SPICE scenario request is incomplete. Remove it before continuing.");
        setPendingSave(pending);
      } catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to read saved SPICE scenario recovery."); }
      finally { setLoadedScope(recoveryScope); }
    }, 0);
    return () => window.clearTimeout(timer);
  }, [ownerId, boardId, recoveryScope, initialRecoveryRevision]);

  useEffect(() => {
    if (loadedScope !== recoveryScope || recoveryError || pendingSave) return;
    const changed = draft.version > 0 || Boolean(editing) || Boolean(draft.entry);
    const timer = window.setTimeout(() => {
      try {
        if (!changed) removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "spice_scenario", "draft");
        else saveAssistantRecovery(window.sessionStorage, ownerId, boardId, { kind: "spice_scenario", key: "draft", request_id: null, revision: draftRevision, input: { draft, draft_revision: draftRevision, editing } });
      } catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to save the SPICE scenario draft."); }
    }, 200);
    return () => window.clearTimeout(timer);
  }, [loadedScope, recoveryScope, recoveryError, pendingSave, draft, draftRevision, editing, ownerId, boardId]);

  useEffect(() => {
    const element = dialog.current;
    if (open && element && !element.open) element.showModal();
    if (!open && element?.open) element.close();
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void assistantApi.scenarios(boardId, revision, controller.signal).then(result => { if (!controller.signal.aborted) setExisting(result.data.scenarios.filter(row => row.has_spice)); }).catch(cause => { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Unable to load scenarios."); });
    return () => controller.abort();
  }, [boardId, revision, open]);

  function updateCircuit(updater: (current: SpiceCircuit) => SpiceCircuit) { setDraft(current => ({ ...current, circuit: updater(current.circuit), version: current.version+1 })); }
  function newScenario() {
    if (busy || pendingSave || draft.version > 0 && !window.confirm("Discard this unpublished SPICE scenario draft and start a new one?")) return;
    try { removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "spice_scenario", "draft"); }
    catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to clear the saved draft."); return; }
    setDraft(current => ({ name: "", description: "", circuit: emptyCircuit(), operating: {}, entry: null, version: current.version+1 }));
    setDraftRevision(revision); setEditing(null); setEntryFormEpoch(value => value+1); setSaved(null); setError(""); setModelPage(0); setExcludedPage(0);
  }
  function saveModel(value: SpiceElement) {
    updateCircuit(current => ({ ...current, elements: [...current.elements.filter(row => row.component_id !== value.component_id), value], excluded_devices: current.excluded_devices.filter(row => row.component_id !== value.component_id) }));
    setDraft(current => ({ ...current, entry: null, version: current.version+1 })); setEditing(null); setEntryFormEpoch(value => value+1);
  }
  async function inspect(id: string) {
    setLoading(true); setError("");
    try {
      const result = await assistantApi.scenario(boardId, revision, id);
      if (!result.inputs.spice) throw new Error("This scenario has no explicit SPICE models.");
      setDraft(current => ({ name: result.inputs.name, description: result.inputs.description ?? "", circuit: structuredClone(result.inputs.spice!), operating: structuredClone({ components: result.inputs.components, traces: result.inputs.traces }), entry: null, version: current.version+1 }));
      setDraftRevision(result.revision); setSaved(null); setEditing(null); setEntryFormEpoch(value => value+1); setModelPage(0); setExcludedPage(0);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to inspect the scenario."); }
    finally { setLoading(false); }
  }
  async function refreshScenarios(targetRevision: number) {
    setLoading(true);
    try { setExisting((await assistantApi.scenarios(boardId, targetRevision)).data.scenarios.filter(row => row.has_spice)); }
    catch (cause) { setError(cause instanceof Error ? `Scenario saved, but the list could not be refreshed: ${cause.message}` : "Scenario saved, but the list could not be refreshed."); }
    finally { setLoading(false); }
  }
  async function save() {
    if (locked || issues.length || !draft.name.trim() || pendingSave || recoveryError || loadedScope !== recoveryScope) return;
    setBusy(true); setError("");
    try {
      const context = await prepareContext();
      if (context.revision !== draftRevision) throw new Error("The board revision changed. Review the model bindings against the current saved board before creating a scenario.");
      const inputs: OperatingScenarioInput = { ...draft.operating, name: draft.name.trim(), description: draft.description.trim(), spice: circuit };
      const records = saveAssistantRecovery(window.sessionStorage, ownerId, boardId, { kind: "spice_scenario", key: "save", request_id: null, revision: draftRevision, input: inputs }, { ttlMs: 24*60*60*1000 });
      setPendingSave(records.find(record => record.kind === "spice_scenario" && record.key === "save") ?? null);
      const result = await assistantApi.saveScenario(boardId, draftRevision, inputs);
      removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "spice_scenario", "save"); setPendingSave(null);
      setSaved({ value: result, version: draft.version }); onSaved(result);
      setBusy(false);
      void refreshScenarios(draftRevision);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to save the model scenario."); }
    finally { setBusy(false); }
  }
  async function retrySavedScenario() {
    if (!pendingSave || pendingSave.kind !== "spice_scenario" || pendingSave.revision === null || busy || recoveryError) return;
    setBusy(true); setError("");
    try {
      const inputs = pendingSave.input as OperatingScenarioInput;
      const result = await assistantApi.saveScenario(boardId, pendingSave.revision, inputs);
      if (result.expected_rev !== pendingSave.revision || result.inputs.name !== inputs.name) throw new Error("The recovered SPICE scenario does not match the saved request.");
      removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "spice_scenario", "save"); setPendingSave(null);
      setSaved({ value: result, version: draft.version }); onSaved(result);
      setBusy(false);
      void refreshScenarios(pendingSave.revision);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to recover the saved SPICE scenario request."); }
    finally { setBusy(false); }
  }
  const allRows = circuit.elements;
  const start = Math.min(modelPage*20, Math.max(0, Math.floor((allRows.length-1)/20)*20));
  const exclusionsStart = Math.min(excludedPage*20, Math.max(0, Math.floor((circuit.excluded_devices.length-1)/20)*20));
  const netLabel = (id: string) => board.netById.get(id)?.label ?? "Missing net";
  const pinLabel = (row: SpiceElement, id: string) => { const pin = board.componentById.get(row.component_id)?.pins.find(pin => pin.id === id); return pin ? `${pin.label} → ${pin.netIds.map(netLabel).join(", ") || "Unassigned"}` : "Missing logical pin"; };

  return <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-analysis-dialog" aria-label="SPICE model scenarios" onCancel={event => { event.preventDefault(); closeDialog(); }}>
    <button type="button" className="pcb-tool" disabled={busy} onClick={closeDialog}>Close SPICE scenarios</button>
    <h2>SPICE model scenarios</h2><p>Define an explicit circuit for saved revision {draftRevision}. Primitive values are assumptions, not verified device specifications. Logical connections are simulated; copper parasitics and excluded loading are absent.</p>
    {!loadedScope ? <p role="status">Checking this account’s saved SPICE draft…</p> : null}
    {recoveryError ? <div role="alert"><p className="pcb-assistant-error">{recoveryError}</p><button type="button" className="pcb-tool" onClick={() => { try { clearAssistantRecovery(window.sessionStorage, ownerId, boardId); setPendingSave(null); setRecoveryError(""); setLoadedScope(recoveryScope); } catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to clear saved recovery."); } }}>Remove invalid assistant recovery</button></div> : null}
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    {pendingSave ? <section className="pcb-assistant-notice" aria-label="Unconfirmed SPICE scenario save"><h3>Recover a saved SPICE scenario</h3><p>This exact immutable input may already have been saved. Retry revision {pendingSave.revision}; the server deduplicates identical scenario content.</p><details><summary>Review exact saved SPICE request</summary><pre>{JSON.stringify(pendingSave.input, null, 2)}</pre></details><button type="button" className="pcb-tool" disabled={busy || Boolean(recoveryError)} onClick={() => void retrySavedScenario()}>{busy ? "Checking saved scenario…" : "Retry saved SPICE scenario"}</button><button type="button" className="pcb-tool" disabled={busy} onClick={() => { if (!window.confirm("Forget this local save identity? If the server saved it, the immutable scenario remains in history.")) return; try { removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "spice_scenario", "save"); setPendingSave(null); } catch (cause) { setRecoveryError(cause instanceof Error ? cause.message : "Unable to clear saved request recovery."); } }}>Forget unresolved save identity</button></section> : null}
    <p className="pcb-analysis-hint">Unpublished circuit and model inputs stay in this browser tab for up to seven days. They are scoped to this account and board, and cleared when you sign out or delete the board.</p>
    {draft.operating.components?.length || draft.operating.traces?.length ? <p>This case also retains {draft.operating.components?.length ?? 0} component operating inputs and {draft.operating.traces?.length ?? 0} trace operating inputs. Editing SPICE bindings preserves those saved calculator inputs.</p> : null}
    {stale ? <div role="alert" className="pcb-assistant-notice"><p>This draft belongs to revision {draftRevision}; the editor is at revision {revision}{dirty ? " with pending changes" : ""}. Earlier inputs are not silently rebound.</p><button type="button" className="pcb-tool" disabled={busy || disabled || dirty || Boolean(pendingSave)} onClick={() => { if (window.confirm(`Bind this draft to current revision ${revision}? The server will revalidate all model and net references when you save.`)) setDraftRevision(revision); }}>Bind draft to current revision</button></div> : null}
    {saved && saved.version === draft.version ? <p role="status" className="pcb-assistant-notice">Saved “{saved.value.inputs.name}” for revision {saved.value.expected_rev}. Use this scenario in Analyses or ask the assistant to simulate it.</p> : null}
    <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={busy || disabled || dirty || Boolean(pendingSave) || loadedScope !== recoveryScope || Boolean(recoveryError)} onClick={newScenario}>New model scenario</button></div>
    <details><summary>Saved SPICE scenarios for revision {revision}</summary>{existing.length ? <ul>{existing.map(row => <li key={row.scenario_id}><button type="button" className="pcb-tool" disabled={busy || loading} onClick={() => void inspect(row.scenario_id)}>Load for review: {row.name}</button> · {row.spice_model_count} models · {row.spice_scope?.replace("_", " ")}</li>)}</ul> : <p>No saved SPICE scenarios for this revision.</p>}{loading ? <p role="status">Loading model bindings…</p> : null}</details>
    <fieldset disabled={locked || loading}><legend>Scenario and circuit scope</legend>
      <label className="field">SPICE scenario name<input value={draft.name} maxLength={120} onChange={event => setDraft(current => ({ ...current, name: event.target.value, version: current.version+1 }))} /></label>
      <label className="field">SPICE scenario description<textarea value={draft.description} maxLength={4000} rows={2} onChange={event => setDraft(current => ({ ...current, description: event.target.value, version: current.version+1 }))} /></label>
      <label className="field">Circuit coverage<select value={circuit.scope_component_ids === null ? "whole" : "scoped"} onChange={event => updateCircuit(current => ({ ...current, scope_component_ids: event.target.value === "whole" ? null : [], boundary_assumptions: null }))}><option value="whole">All fitted board devices</option><option value="scoped">Explicit subcircuit</option></select></label>
      {circuit.scope_component_ids !== null ? <><button type="button" className="pcb-tool" disabled={!selectedFitted.length || selectedFitted.length > 2000} onClick={() => updateCircuit(current => ({ ...current, scope_component_ids: selectedFitted }))}>Use editor component selection</button>{selectedFitted.length > 2000 ? <p>The editor selection contains {selectedFitted.length} fitted devices; select at most 2000 for this bounded solve.</p> : null}<AnalysisEntityPicker label="Scope devices" action="scope device" choices={fitted} value={circuit.scope_component_ids} max={2000} onChange={ids => updateCircuit(current => ({ ...current, scope_component_ids: ids }))} /><label className="field">Boundary and absent-loading assumptions<textarea value={circuit.boundary_assumptions ?? ""} maxLength={1000} rows={2} onChange={event => updateCircuit(current => ({ ...current, boundary_assumptions: event.target.value }))} /></label></> : null}
      <p>{eligible.size} in-scope devices · {circuit.elements.length} modeled · {circuit.excluded_devices.length} explicitly excluded. Every in-scope fitted device needs a model or an explicit exclusion.</p>
    </fieldset>
    <SpicePrimitiveForm key={`${editing ? `edit-${editing.component_id}` : "new-model"}:${entryFormEpoch}`} board={board} eligible={eligible} initial={editing} initialDraft={draft.entry} disabled={locked || loading} onDraftChange={entry => setDraft(current => ({ ...current, entry, version: current.version+1 }))} onSave={saveModel} onCancel={() => { setEditing(null); setDraft(current => ({ ...current, entry: null, version: current.version+1 })); setEntryFormEpoch(value => value+1); }} />
    <details open={allRows.length > 0}><summary>Review model bindings ({allRows.length})</summary><div className="pcb-analysis-table" tabIndex={0} role="region" aria-label="Model binding review table"><table><thead><tr><th>Device / model</th><th>Polarity and nets</th><th>Values and assumptions</th><th>Actions</th></tr></thead><tbody>{allRows.slice(start, start+20).map(row => <tr key={row.component_id}><th scope="row">{board.componentById.get(row.component_id)?.label ?? "Missing device"}<br />{row.model.replaceAll("_", " ")}</th><td>+ {pinLabel(row, row.positive_pin_id)}<br />− {pinLabel(row, row.negative_pin_id)}</td><td><dl>{modelQuantities(row).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl><p>{row.source_note}</p></td><td><button type="button" className="pcb-tool" disabled={locked} onClick={() => setEditing(row)}>Edit {board.componentById.get(row.component_id)?.label ?? "model"}</button><button type="button" className="pcb-tool" disabled={locked} onClick={() => updateCircuit(current => ({ ...current, elements: current.elements.filter(item => item.component_id !== row.component_id) }))}>Remove model {board.componentById.get(row.component_id)?.label ?? "device"}</button></td></tr>)}</tbody></table></div>{allRows.length > 20 ? <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={start === 0} onClick={() => setModelPage(Math.max(0, Math.floor(start/20)-1))}>Previous models</button><span>{start+1}–{Math.min(start+20, allRows.length)} of {allRows.length}</span><button type="button" className="pcb-tool" disabled={start+20 >= allRows.length} onClick={() => setModelPage(Math.floor(start/20)+1)}>Next models</button></div> : null}</details>
    <form onSubmit={event => { event.preventDefault(); const data = new FormData(event.currentTarget); const id = String(data.get("exclude_device") ?? ""); const reason = String(data.get("exclude_reason") ?? "").trim(); if (!eligible.has(id) || !reason || reason.length > 1000) { setError("Choose an in-scope device and describe why it is excluded."); return; } updateCircuit(current => ({ ...current, elements: current.elements.filter(row => row.component_id !== id), excluded_devices: [...current.excluded_devices.filter(row => row.component_id !== id), { component_id: id, reason }] })); event.currentTarget.reset(); }}><fieldset disabled={locked || loading}><legend>Explicit device exclusions</legend><p>Exclusions remove device loading and behavior. Record the reason so the limitations remain visible.</p><label className="field">Search excluded devices<input type="search" value={excludeSearch} onChange={event => setExcludeSearch(event.target.value)} /></label>{exclusionChoices.length > 50 ? <p>Showing 50 of {exclusionChoices.length} matches. Refine the search to find other exclusions.</p> : null}<label className="field">Excluded device<select name="exclude_device" required defaultValue=""><option value="">Choose a device</option>{exclusionChoices.slice(0, 50).map(row => <option key={row.id} value={row.id}>{row.label}</option>)}</select></label><label className="field">Exclusion reason<textarea name="exclude_reason" required maxLength={1000} rows={2} /></label><button type="submit" className="pcb-tool">Add explicit exclusion</button></fieldset></form>
    {circuit.excluded_devices.length ? <><ul>{circuit.excluded_devices.slice(exclusionsStart, exclusionsStart+20).map(row => <li key={row.component_id}><strong>{board.componentById.get(row.component_id)?.label ?? "Missing device"}</strong> · {row.reason}<button type="button" className="pcb-tool" disabled={locked} onClick={() => updateCircuit(current => ({ ...current, excluded_devices: current.excluded_devices.filter(item => item.component_id !== row.component_id) }))}>Remove exclusion {board.componentById.get(row.component_id)?.label ?? "device"}</button></li>)}</ul>{circuit.excluded_devices.length > 20 ? <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={exclusionsStart === 0} onClick={() => setExcludedPage(Math.max(0, Math.floor(exclusionsStart/20)-1))}>Previous exclusions</button><button type="button" className="pcb-tool" disabled={exclusionsStart+20 >= circuit.excluded_devices.length} onClick={() => setExcludedPage(Math.floor(exclusionsStart/20)+1)}>Next exclusions</button></div> : null}</> : null}
    <fieldset disabled={locked || loading}><legend>Reference and saved observations</legend><AnalysisEntityPicker label="Circuit reference" action="reference" choices={observedChoices} value={circuit.reference_net_id ? [circuit.reference_net_id] : []} max={1} onChange={ids => updateCircuit(current => ({ ...current, reference_net_id: ids[0] ?? "" }))} /><AnalysisEntityPicker label="Voltage observations" action="voltage observation" choices={observedChoices.filter(row => row.id !== circuit.reference_net_id)} value={circuit.observe_net_ids} onChange={ids => updateCircuit(current => ({ ...current, observe_net_ids: ids }))} /><AnalysisEntityPicker label="Source current observations" action="source current observation" choices={circuit.elements.filter(row => row.model === "voltage_source").map(row => ({ id: row.component_id, label: board.componentById.get(row.component_id)?.label ?? "Missing source" }))} value={circuit.observe_voltage_source_ids} onChange={ids => updateCircuit(current => ({ ...current, observe_voltage_source_ids: ids }))} /></fieldset>
    {issues.length ? <div className="pcb-assistant-notice"><strong>Inputs required before saving</strong><ul>{issues.slice(0, 20).map((issue, index) => <li key={`${index}:${issue}`}>{issue}</li>)}</ul>{issues.length > 20 ? <p>{issues.length-20} additional input issues remain.</p> : null}</div> : <p>All in-scope devices and observations are covered. The server will independently validate the saved revision and bindings.</p>}
    <button type="button" className="pcb-tool" disabled={locked || loading || issues.length > 0 || !draft.name.trim()} onClick={() => void save()}>{busy ? "Saving model scenario…" : "Save immutable SPICE scenario"}</button>
  </dialog>;
}
