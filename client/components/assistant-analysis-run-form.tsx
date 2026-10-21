"use client";

import { useDeferredValue, useState, type FormEvent } from "react";
import type { AnalysisRun, SavedScenario, ScenarioSummary, SpiceAnalysis } from "@/lib/assistant-analysis-contracts";
import { analysisRunFromForm } from "@/lib/assistant-analysis-input";
import type { SpiceBoardChoices } from "@/lib/assistant-spice-board";
import { AnalysisQuantity } from "./assistant-analysis-fields";
import { AssistantSpiceScenarioReview } from "./assistant-spice-scenario-review";

export function AssistantAnalysisRunForm({ scenarios, scenarioId, onScenario, scenario, board, disabled, submitting, onRun, onError }: { scenarios: ScenarioSummary[]; scenarioId: string; onScenario: (id: string) => void; scenario: SavedScenario | null; board: SpiceBoardChoices | null; disabled: boolean; submitting: boolean; onRun: (run: AnalysisRun) => void; onError: (message: string) => void }) {
  const [kind, setKind] = useState<SpiceAnalysis["kind"]>("op");
  const [sourceId, setSourceId] = useState("");
  const [sourceSearch, setSourceSearch] = useState("");
  const deferred = useDeferredValue(sourceSearch.trim().toLowerCase());
  const circuit = scenario?.scenario_id === scenarioId ? scenario.inputs.spice : undefined;
  const sources = circuit?.elements.filter(row => row.model === "voltage_source" || row.model === "current_source") ?? [];
  const label = (id: string) => board?.componentById.get(id)?.label ?? id;
  const matches = sources.filter(row => label(row.component_id).toLowerCase().includes(deferred) || row.component_id === deferred);
  const visible = matches.slice(0, 50);
  const source = sources.find(row => row.component_id === sourceId);
  if (source && !visible.some(row => row.component_id === sourceId)) visible.unshift(source);
  const hasAc = sources.some(row => row.model === "voltage_source" ? row.ac_magnitude_v > 0 : row.model === "current_source" && row.ac_magnitude_a > 0);
  const acBlocked = kind === "ac" && !hasAc;
  const unit = source?.model === "current_source" ? "A" : "V";

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      if (!circuit) throw new Error("Choose a saved model scenario for the current revision.");
      if (acBlocked) throw new Error("AC analysis needs a nonzero AC excitation in the saved source models.");
      if (kind === "dc" && !sources.some(row => row.component_id === sourceId)) throw new Error("Choose an independent source from this scenario.");
      onRun(analysisRunFromForm(kind, new FormData(event.currentTarget)));
    } catch (cause) { onError(cause instanceof Error ? cause.message : "Unable to configure analysis."); }
  }

  return <form onSubmit={submit}><fieldset disabled={disabled || submitting}><legend>Run a saved model scenario</legend>
    <label className="field">Analysis scenario<select value={scenarioId} onChange={event => { onScenario(event.target.value); setSourceId(""); }} required><option value="">Choose a saved scenario</option>{scenarios.map(row => <option key={row.scenario_id} value={row.scenario_id}>{row.name} · {row.spice_model_count} models · case {row.scenario_id.slice(0, 8)}</option>)}</select></label>
    {scenarioId && !circuit ? <p role="status">Loading saved model prerequisites…</p> : null}
    {circuit ? <p>Explicit user models: {circuit.elements.length} · exclusions: {circuit.excluded_devices.length} · {circuit.scope_component_ids === null ? "all fitted devices" : `${circuit.scope_component_ids.length} scoped devices`}. {circuit.boundary_assumptions}</p> : null}
    {circuit && scenario ? <AssistantSpiceScenarioReview key={scenario.scenario_id} scenario={scenario} board={board} contextLabel="Model inputs selected for a new run" /> : null}
    <label className="field">Analysis type<select value={kind} onChange={event => setKind(event.target.value as SpiceAnalysis["kind"])}><option value="op">Operating point</option><option value="dc">DC source sweep</option><option value="ac">AC frequency response</option><option value="tran">Transient response</option></select></label>
    <div className="pcb-assistant-scenario-grid" key={`${scenarioId}:${kind}`}>
      {kind === "dc" ? <><label className="field">Search sweep sources<input type="search" value={sourceSearch} onChange={event => setSourceSearch(event.target.value)} /></label><label className="field">Independent sweep source<select name="source_component_id" value={sourceId} onChange={event => setSourceId(event.target.value)} required><option value="">Choose a modeled source</option>{visible.map(row => <option key={row.component_id} value={row.component_id}>{label(row.component_id)} · {row.model === "voltage_source" ? "voltage" : "current"}</option>)}</select></label>{matches.length > 50 ? <p>Showing 50 of {matches.length} matching sources. Refine the search.</p> : null}<AnalysisQuantity name="start" label={`Sweep start (${unit})`} min={-1e12} /><AnalysisQuantity name="stop" label={`Sweep stop (${unit})`} min={-1e12} /><AnalysisQuantity name="step" label={`Sweep step (${unit})`} min={Number.MIN_VALUE} /></> : kind === "ac" ? <><AnalysisQuantity name="start_hz" label="Start frequency (Hz)" min={Number.MIN_VALUE} /><AnalysisQuantity name="stop_hz" label="Stop frequency (Hz)" min={Number.MIN_VALUE} /><AnalysisQuantity name="points_per_decade" label="Points per decade" min={1} max={1000} integer /></> : kind === "tran" ? <><AnalysisQuantity name="step_s" label="Requested maximum time step (s)" min={Number.MIN_VALUE} /><AnalysisQuantity name="start_s" label="Output start time (s)" value={0} min={0} /><AnalysisQuantity name="stop_s" label="Stop time (s)" min={Number.MIN_VALUE} /></> : <p>Solves the explicit sources and device models at their DC operating point. Pulse and sine sources use the defined DC operating-point semantics of the simulator.</p>}
    </div>
    {acBlocked && circuit ? <p className="pcb-assistant-notice">The saved models have no nonzero AC excitation. Create a reviewed scenario with an explicit source AC magnitude before running AC analysis.</p> : null}
    <button type="submit" className="pcb-tool" disabled={!circuit || acBlocked}>{submitting ? "Submitting analysis…" : "Run analysis"}</button>
    <p>Runs are pinned to this saved revision and scenario. They reserve bounded compute and may reuse an identical completed result. No board edits or model-provider request are performed.</p>
  </fieldset></form>;
}
