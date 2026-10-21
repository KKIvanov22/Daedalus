"use client";

import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { assistantApi } from "@/lib/assistant-api";
import type { CreatedScenario, OperatingScenarioInput, ScenarioSummary, SpiceCircuit, SpiceElement } from "@/lib/assistant-analysis-contracts";
import { modeledNets, spiceCircuitIssues, type SpiceBoardChoices } from "@/lib/assistant-spice-board";
import type { AssistantContext } from "./assistant-panel";
import { AnalysisEntityPicker } from "./assistant-analysis-fields";
import { modelQuantities } from "@/lib/assistant-spice-display";
import { SpicePrimitiveForm } from "./assistant-spice-primitive-form";

const emptyCircuit = (): SpiceCircuit => ({ schema_version: "spice/1", elements: [], excluded_devices: [], reference_net_id: "", observe_net_ids: [], observe_voltage_source_ids: [], scope_component_ids: null, boundary_assumptions: null });
type Draft = { name: string; description: string; circuit: SpiceCircuit; operating: Pick<OperatingScenarioInput, "components" | "traces">; version: number };
type Props = { boardId: string; revision: number; initialRevision: number; board: SpiceBoardChoices; open: boolean; disabled: boolean; dirty: boolean; selected: string[]; prepareContext: () => Promise<AssistantContext>; onClose: () => void; onSaved: (scenario: CreatedScenario) => void };

export function AssistantSpiceScenarioEditor({ boardId, revision, initialRevision, board, open, disabled, dirty, selected, prepareContext, onClose, onSaved }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState<Draft>(() => ({ name: "", description: "", circuit: emptyCircuit(), operating: {}, version: 0 }));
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
  const circuit = draft.circuit;
  const fitted = useMemo(() => board.components.filter(row => row.fitted), [board]);
  const eligible = useMemo(() => circuit.scope_component_ids === null ? new Set(fitted.map(row => row.id)) : new Set(circuit.scope_component_ids), [circuit.scope_component_ids, fitted]);
  const observedChoices = useMemo(() => { const nets = modeledNets(board, circuit); return board.nets.filter(row => nets.has(row.id)); }, [board, circuit]);
  const issues = useMemo(() => spiceCircuitIssues(board, circuit), [board, circuit]);
  const stale = draftRevision !== revision || dirty;
  const locked = busy || disabled || stale;
  const selectedFitted = [...new Set(selected)].filter(id => board.componentById.get(id)?.fitted);
  const modelIds = new Set(circuit.elements.map(row => row.component_id));
  const exclusionChoices = fitted.filter(row => eligible.has(row.id) && !modelIds.has(row.id) && (row.label.toLowerCase().includes(exclusionQuery) || row.id === exclusionQuery));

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
    setDraft(current => ({ name: "", description: "", circuit: emptyCircuit(), operating: {}, version: current.version+1 }));
    setDraftRevision(revision); setEditing(null); setSaved(null); setError(""); setModelPage(0); setExcludedPage(0);
  }
  function saveModel(value: SpiceElement) {
    updateCircuit(current => ({ ...current, elements: [...current.elements.filter(row => row.component_id !== value.component_id), value], excluded_devices: current.excluded_devices.filter(row => row.component_id !== value.component_id) }));
    setEditing(null);
  }
  async function inspect(id: string) {
    setLoading(true); setError("");
    try {
      const result = await assistantApi.scenario(boardId, revision, id);
      if (!result.inputs.spice) throw new Error("This scenario has no explicit SPICE models.");
      setDraft(current => ({ name: result.inputs.name, description: result.inputs.description ?? "", circuit: structuredClone(result.inputs.spice!), operating: structuredClone({ components: result.inputs.components, traces: result.inputs.traces }), version: current.version+1 }));
      setDraftRevision(result.revision); setSaved(null); setEditing(null); setModelPage(0); setExcludedPage(0);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to inspect the scenario."); }
    finally { setLoading(false); }
  }
  async function save() {
    if (locked || issues.length || !draft.name.trim()) return;
    setBusy(true); setError("");
    try {
      const context = await prepareContext();
      if (context.revision !== draftRevision) throw new Error("The board revision changed. Review the model bindings against the current saved board before creating a scenario.");
      const result = await assistantApi.saveScenario(boardId, draftRevision, { ...draft.operating, name: draft.name.trim(), description: draft.description.trim(), spice: circuit });
      setSaved({ value: result, version: draft.version }); onSaved(result);
      setExisting((await assistantApi.scenarios(boardId, draftRevision)).data.scenarios.filter(row => row.has_spice));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to save the model scenario."); }
    finally { setBusy(false); }
  }
  const allRows = circuit.elements;
  const start = Math.min(modelPage*20, Math.max(0, Math.floor((allRows.length-1)/20)*20));
  const exclusionsStart = Math.min(excludedPage*20, Math.max(0, Math.floor((circuit.excluded_devices.length-1)/20)*20));
  const netLabel = (id: string) => board.netById.get(id)?.label ?? "Missing net";
  const pinLabel = (row: SpiceElement, id: string) => { const pin = board.componentById.get(row.component_id)?.pins.find(pin => pin.id === id); return pin ? `${pin.label} → ${pin.netIds.map(netLabel).join(", ") || "Unassigned"}` : "Missing logical pin"; };

  return <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-analysis-dialog" aria-label="SPICE model scenarios" onCancel={event => { if (busy) event.preventDefault(); }} onClose={onClose}>
    <button type="button" className="pcb-tool" disabled={busy} onClick={() => dialog.current?.close()}>Close SPICE scenarios</button>
    <h2>SPICE model scenarios</h2><p>Define an explicit circuit for saved revision {draftRevision}. Primitive values are assumptions, not verified device specifications. Logical connections are simulated; copper parasitics and excluded loading are absent.</p>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    {draft.operating.components?.length || draft.operating.traces?.length ? <p>This case also retains {draft.operating.components?.length ?? 0} component operating inputs and {draft.operating.traces?.length ?? 0} trace operating inputs. Editing SPICE bindings preserves those saved calculator inputs.</p> : null}
    {stale ? <p role="alert" className="pcb-assistant-notice">This draft belongs to revision {draftRevision}; the editor is at revision {revision}{dirty ? " with pending changes" : ""}. Save or refresh the board, then create a new scenario and review its bindings. Earlier inputs are not silently rebound.</p> : null}
    {saved && saved.version === draft.version ? <p role="status" className="pcb-assistant-notice">Saved “{saved.value.inputs.name}” for revision {saved.value.expected_rev}. Use this scenario in Analyses or ask the assistant to simulate it.</p> : null}
    <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={busy || disabled || dirty} onClick={newScenario}>New model scenario</button></div>
    <details><summary>Saved SPICE scenarios for revision {revision}</summary>{existing.length ? <ul>{existing.map(row => <li key={row.scenario_id}><button type="button" className="pcb-tool" disabled={busy || loading} onClick={() => void inspect(row.scenario_id)}>Load for review: {row.name}</button> · {row.spice_model_count} models · {row.spice_scope?.replace("_", " ")}</li>)}</ul> : <p>No saved SPICE scenarios for this revision.</p>}{loading ? <p role="status">Loading model bindings…</p> : null}</details>
    <fieldset disabled={locked || loading}><legend>Scenario and circuit scope</legend>
      <label className="field">SPICE scenario name<input value={draft.name} maxLength={120} onChange={event => setDraft(current => ({ ...current, name: event.target.value, version: current.version+1 }))} /></label>
      <label className="field">SPICE scenario description<textarea value={draft.description} maxLength={4000} rows={2} onChange={event => setDraft(current => ({ ...current, description: event.target.value, version: current.version+1 }))} /></label>
      <label className="field">Circuit coverage<select value={circuit.scope_component_ids === null ? "whole" : "scoped"} onChange={event => updateCircuit(current => ({ ...current, scope_component_ids: event.target.value === "whole" ? null : [], boundary_assumptions: null }))}><option value="whole">All fitted board devices</option><option value="scoped">Explicit subcircuit</option></select></label>
      {circuit.scope_component_ids !== null ? <><button type="button" className="pcb-tool" disabled={!selectedFitted.length || selectedFitted.length > 2000} onClick={() => updateCircuit(current => ({ ...current, scope_component_ids: selectedFitted }))}>Use editor component selection</button>{selectedFitted.length > 2000 ? <p>The editor selection contains {selectedFitted.length} fitted devices; select at most 2000 for this bounded solve.</p> : null}<AnalysisEntityPicker label="Scope devices" action="scope device" choices={fitted} value={circuit.scope_component_ids} max={2000} onChange={ids => updateCircuit(current => ({ ...current, scope_component_ids: ids }))} /><label className="field">Boundary and absent-loading assumptions<textarea value={circuit.boundary_assumptions ?? ""} maxLength={1000} rows={2} onChange={event => updateCircuit(current => ({ ...current, boundary_assumptions: event.target.value }))} /></label></> : null}
      <p>{eligible.size} in-scope devices · {circuit.elements.length} modeled · {circuit.excluded_devices.length} explicitly excluded. Every in-scope fitted device needs a model or an explicit exclusion.</p>
    </fieldset>
    <SpicePrimitiveForm key={editing ? `edit-${editing.component_id}` : "new-model"} board={board} eligible={eligible} initial={editing} disabled={locked || loading} onSave={saveModel} onCancel={() => setEditing(null)} />
    <details open={allRows.length > 0}><summary>Review model bindings ({allRows.length})</summary><div className="pcb-analysis-table" tabIndex={0} role="region" aria-label="Model binding review table"><table><thead><tr><th>Device / model</th><th>Polarity and nets</th><th>Values and assumptions</th><th>Actions</th></tr></thead><tbody>{allRows.slice(start, start+20).map(row => <tr key={row.component_id}><th scope="row">{board.componentById.get(row.component_id)?.label ?? "Missing device"}<br />{row.model.replaceAll("_", " ")}</th><td>+ {pinLabel(row, row.positive_pin_id)}<br />− {pinLabel(row, row.negative_pin_id)}</td><td><dl>{modelQuantities(row).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl><p>{row.source_note}</p></td><td><button type="button" className="pcb-tool" disabled={locked} onClick={() => setEditing(row)}>Edit {board.componentById.get(row.component_id)?.label ?? "model"}</button><button type="button" className="pcb-tool" disabled={locked} onClick={() => updateCircuit(current => ({ ...current, elements: current.elements.filter(item => item.component_id !== row.component_id) }))}>Remove model {board.componentById.get(row.component_id)?.label ?? "device"}</button></td></tr>)}</tbody></table></div>{allRows.length > 20 ? <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={start === 0} onClick={() => setModelPage(Math.max(0, Math.floor(start/20)-1))}>Previous models</button><span>{start+1}–{Math.min(start+20, allRows.length)} of {allRows.length}</span><button type="button" className="pcb-tool" disabled={start+20 >= allRows.length} onClick={() => setModelPage(Math.floor(start/20)+1)}>Next models</button></div> : null}</details>
    <form onSubmit={event => { event.preventDefault(); const data = new FormData(event.currentTarget); const id = String(data.get("exclude_device") ?? ""); const reason = String(data.get("exclude_reason") ?? "").trim(); if (!eligible.has(id) || !reason || reason.length > 1000) { setError("Choose an in-scope device and describe why it is excluded."); return; } updateCircuit(current => ({ ...current, elements: current.elements.filter(row => row.component_id !== id), excluded_devices: [...current.excluded_devices.filter(row => row.component_id !== id), { component_id: id, reason }] })); event.currentTarget.reset(); }}><fieldset disabled={locked || loading}><legend>Explicit device exclusions</legend><p>Exclusions remove device loading and behavior. Record the reason so the limitations remain visible.</p><label className="field">Search excluded devices<input type="search" value={excludeSearch} onChange={event => setExcludeSearch(event.target.value)} /></label>{exclusionChoices.length > 50 ? <p>Showing 50 of {exclusionChoices.length} matches. Refine the search to find other exclusions.</p> : null}<label className="field">Excluded device<select name="exclude_device" required defaultValue=""><option value="">Choose a device</option>{exclusionChoices.slice(0, 50).map(row => <option key={row.id} value={row.id}>{row.label}</option>)}</select></label><label className="field">Exclusion reason<textarea name="exclude_reason" required maxLength={1000} rows={2} /></label><button type="submit" className="pcb-tool">Add explicit exclusion</button></fieldset></form>
    {circuit.excluded_devices.length ? <><ul>{circuit.excluded_devices.slice(exclusionsStart, exclusionsStart+20).map(row => <li key={row.component_id}><strong>{board.componentById.get(row.component_id)?.label ?? "Missing device"}</strong> · {row.reason}<button type="button" className="pcb-tool" disabled={locked} onClick={() => updateCircuit(current => ({ ...current, excluded_devices: current.excluded_devices.filter(item => item.component_id !== row.component_id) }))}>Remove exclusion {board.componentById.get(row.component_id)?.label ?? "device"}</button></li>)}</ul>{circuit.excluded_devices.length > 20 ? <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={exclusionsStart === 0} onClick={() => setExcludedPage(Math.max(0, Math.floor(exclusionsStart/20)-1))}>Previous exclusions</button><button type="button" className="pcb-tool" disabled={exclusionsStart+20 >= circuit.excluded_devices.length} onClick={() => setExcludedPage(Math.floor(exclusionsStart/20)+1)}>Next exclusions</button></div> : null}</> : null}
    <fieldset disabled={locked || loading}><legend>Reference and saved observations</legend><AnalysisEntityPicker label="Circuit reference" action="reference" choices={observedChoices} value={circuit.reference_net_id ? [circuit.reference_net_id] : []} max={1} onChange={ids => updateCircuit(current => ({ ...current, reference_net_id: ids[0] ?? "" }))} /><AnalysisEntityPicker label="Voltage observations" action="voltage observation" choices={observedChoices.filter(row => row.id !== circuit.reference_net_id)} value={circuit.observe_net_ids} onChange={ids => updateCircuit(current => ({ ...current, observe_net_ids: ids }))} /><AnalysisEntityPicker label="Source current observations" action="source current observation" choices={circuit.elements.filter(row => row.model === "voltage_source").map(row => ({ id: row.component_id, label: board.componentById.get(row.component_id)?.label ?? "Missing source" }))} value={circuit.observe_voltage_source_ids} onChange={ids => updateCircuit(current => ({ ...current, observe_voltage_source_ids: ids }))} /></fieldset>
    {issues.length ? <div className="pcb-assistant-notice"><strong>Inputs required before saving</strong><ul>{issues.slice(0, 20).map((issue, index) => <li key={`${index}:${issue}`}>{issue}</li>)}</ul>{issues.length > 20 ? <p>{issues.length-20} additional input issues remain.</p> : null}</div> : <p>All in-scope devices and observations are covered. The server will independently validate the saved revision and bindings.</p>}
    <button type="button" className="pcb-tool" disabled={locked || loading || issues.length > 0 || !draft.name.trim()} onClick={() => void save()}>{busy ? "Saving model scenario…" : "Save immutable SPICE scenario"}</button><p className="pcb-analysis-hint">Saved scenarios are immutable. Loading for review and changing inputs creates a separate saved case. Closing keeps this draft in the open editor until the assistant tab or page is closed.</p>
  </dialog>;
}
