"use client";

import { useState } from "react";
import type { AnalysisSignal, SavedScenario, SignalReference } from "@/lib/assistant-analysis-contracts";
import type { SpiceBoardChoices } from "@/lib/assistant-spice-board";
import { modelQuantities } from "@/lib/assistant-spice-display";

export function AssistantSpiceScenarioReview({ scenario, board, contextLabel, signals = [], reference }: { scenario: SavedScenario; board: SpiceBoardChoices | null; contextLabel: string; signals?: AnalysisSignal[]; reference?: SignalReference }) {
  const [page, setPage] = useState(0);
  const [exclusionPage, setExclusionPage] = useState(0);
  const circuit = scenario.inputs.spice;
  if (!circuit) return <p>This scenario contains no SPICE model bindings.</p>;
  const start = Math.min(page*20, Math.max(0, Math.floor((circuit.elements.length-1)/20)*20));
  const exclusionStart = Math.min(exclusionPage*20, Math.max(0, Math.floor((circuit.excluded_devices.length-1)/20)*20));
  const known = new Map(signals.filter(row => row.label).map(row => [row.id, row.label!]));
  const componentLabel = (id: string) => board?.componentById.get(id)?.label ?? known.get(id) ?? `Component ${id}`;
  const netLabel = (id: string) => board?.netById.get(id)?.label ?? known.get(id) ?? `Net ${id}`;
  function download() {
    const blob = new Blob([JSON.stringify(scenario, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob), link = document.createElement("a");
    link.href = url; link.download = `scenario-${scenario.scenario_id}.json`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <details className="pcb-analysis-scenario-review"><summary>Saved model inputs and assumptions: {scenario.inputs.name}</summary>
    <p>Revision {scenario.revision} · {circuit.elements.length} models · {circuit.excluded_devices.length} exclusions · {circuit.scope_component_ids === null ? "all fitted devices" : `${circuit.scope_component_ids.length} scoped devices`}</p><p>{scenario.inputs.description}</p><p>Reference: {reference?.id === circuit.reference_net_id ? reference.label : netLabel(circuit.reference_net_id)}. These are unverified user assumptions.</p>{circuit.boundary_assumptions ? <p>Boundary/loading assumptions: {circuit.boundary_assumptions}</p> : null}
    {!board ? <p>Historical logical-pin IDs are preserved below. Current-board pin labels and connectivity have not been substituted into this earlier scenario.</p> : null}
    <div className="pcb-analysis-table" tabIndex={0} role="region" aria-label={contextLabel}><table><thead><tr><th>Device / model</th><th>Logical polarity</th><th>Parameters and source</th></tr></thead><tbody>{circuit.elements.slice(start, start+20).map(row => {
      const component = board?.componentById.get(row.component_id);
      const pin = (id: string) => { const value = component?.pins.find(row => row.id === id); return value ? `${value.label} → ${value.netIds.map(netLabel).join(", ") || "Unassigned"}` : id; };
      return <tr key={row.component_id}><th scope="row">{componentLabel(row.component_id)}<br />{row.model.replaceAll("_", " ")}</th><td>+ {pin(row.positive_pin_id)}<br />− {pin(row.negative_pin_id)}</td><td><dl>{modelQuantities(row).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl><p>{row.source_note}</p></td></tr>;
    })}</tbody></table></div>
    {circuit.elements.length > 20 ? <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={start === 0} onClick={() => setPage(Math.max(0, Math.floor(start/20)-1))}>Previous input models</button><span>{start+1}–{Math.min(start+20, circuit.elements.length)} of {circuit.elements.length}</span><button type="button" className="pcb-tool" disabled={start+20 >= circuit.elements.length} onClick={() => setPage(Math.floor(start/20)+1)}>Next input models</button></div> : null}
    {circuit.excluded_devices.length ? <details><summary>Excluded devices ({circuit.excluded_devices.length})</summary><ul>{circuit.excluded_devices.slice(exclusionStart, exclusionStart+20).map(row => <li key={row.component_id}>{componentLabel(row.component_id)}: {row.reason}</li>)}</ul>{circuit.excluded_devices.length > 20 ? <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={exclusionStart === 0} onClick={() => setExclusionPage(Math.max(0, Math.floor(exclusionStart/20)-1))}>Previous input exclusions</button><span>{exclusionStart+1}–{Math.min(exclusionStart+20, circuit.excluded_devices.length)} of {circuit.excluded_devices.length}</span><button type="button" className="pcb-tool" disabled={exclusionStart+20 >= circuit.excluded_devices.length} onClick={() => setExclusionPage(Math.floor(exclusionStart/20)+1)}>Next input exclusions</button></div> : null}</details> : null}
    <p>Input SHA-256: {scenario.input_sha256}. Displayed quantities are rounded for readability; the downloaded scenario preserves the full saved values.</p><button type="button" className="pcb-tool" onClick={download}>Download saved input scenario</button>
  </details>;
}
