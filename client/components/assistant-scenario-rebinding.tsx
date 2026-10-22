"use client";

import { useEffect, useRef, useState } from "react";
import { assistantApi } from "@/lib/assistant-api";
import type { SavedScenario } from "@/lib/assistant-analysis-contracts";
import { rebindingApi, type HistoricalScenario, type RebindingPreview, type ReboundScenario } from "@/lib/assistant-rebinding-api";
import type { AssistantContext } from "./assistant-panel";
import { ScenarioReuseHistory } from "./assistant-scenario-reuse-history";
import { AssistantSpiceScenarioReview } from "./assistant-spice-scenario-review";

type Props = { boardId: string; revision: number; open: boolean; dirty: boolean; disabled: boolean; prepareContext: () => Promise<AssistantContext>; onClose: () => void; onSaved: (scenario: ReboundScenario) => void };
const message = (cause: unknown) => cause instanceof Error ? cause.message : "Unable to review scenario reuse.";
const fieldNames: Record<string, string> = { identity: "Device or net identity", placement_nm: "Placement (nm / degrees)", logical_connections: "Logical pad assignments", model_pin_nets: "Exact modeled pin connections", conductor_geometry_nm: "Conductor geometry (nm)", thickness_nm: "Board thickness (nm)", layers: "Stackup and layer values", constraints: "Design constraints", outline: "Board outline", net_classes: "Net class rules", components: "All board components", terminals: "All physical pad assignments", traces: "Board tracks", vias: "Board vias", zones: "Copper zones", keepouts: "Keepouts" };

function OperatingInputs({ scenario }: { scenario: SavedScenario }) {
  const [page, setPage] = useState(0);
  const rows = [...(scenario.inputs.components ?? []).map(value => ({ kind: "Component", value })), ...(scenario.inputs.traces ?? []).map(value => ({ kind: "Trace", value }))];
  return rows.length ? <details><summary>Original operating assumptions ({rows.length})</summary><p>Original stable IDs and full SI field values are preserved. These are unverified user inputs.</p>{rows.slice(page*10, page*10+10).map((row, index) => <article key={index}><h4>{row.kind}</h4><dl>{Object.entries(row.value).map(([key, value]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{typeof value === "object" && value !== null ? <pre>{JSON.stringify(value, null, 2)}</pre> : String(value ?? "Not supplied")}</dd></div>)}</dl></article>)}<div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={!page} onClick={() => setPage(current => current-1)}>Previous operating inputs</button><span>{page*10+1}–{Math.min(page*10+10, rows.length)} of {rows.length}</span><button type="button" className="pcb-tool" disabled={(page+1)*10 >= rows.length} onClick={() => setPage(current => current+1)}>Next operating inputs</button></div></details> : null;
}

export function AssistantScenarioRebinding({ boardId, revision, open, dirty, disabled, prepareContext, onClose, onSaved }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [filter, setFilter] = useState("");
  const [filterRevision, setFilterRevision] = useState<number | undefined>();
  const [cursors, setCursors] = useState<string[]>([]);
  const [list, setList] = useState<{ scenarios: HistoricalScenario[]; next_cursor: string | null; board_current_revision: number } | null>(null);
  const [loaded, setLoaded] = useState("");
  const [selected, setSelected] = useState<HistoricalScenario | null>(null);
  const [original, setOriginal] = useState<SavedScenario | null>(null);
  const [review, setReview] = useState<RebindingPreview | null>(null);
  const [reviewCursors, setReviewCursors] = useState<string[]>([]);
  const [acknowledged, setAcknowledged] = useState(false);
  const [saved, setSaved] = useState<ReboundScenario | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const before = cursors.at(-1);
  const scope = `${boardId}:${revision}:${filterRevision ?? "all"}:${before ?? ""}:${refresh}`;
  const knownRevision = Math.max(revision, list?.board_current_revision ?? revision, original?.board_current_revision ?? revision);
  const blocked = dirty || disabled || knownRevision > revision;
  const activeReview = review?.source_scenario_id === selected?.scenario_id && review?.target_rev === revision ? review : null;
  const activeSaved = saved?.expected_rev === revision && saved.source_scenario_id === selected?.scenario_id ? saved : null;
  const activeOriginal = original?.scenario_id === selected?.scenario_id ? original : null;

  useEffect(() => {
    const element = dialog.current;
    if (open && element && !element.open) element.showModal();
    if (!open && element?.open) element.close();
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void rebindingApi.scenarios(boardId, filterRevision, before, controller.signal).then(result => { if (!controller.signal.aborted) { setList(result); setLoaded(scope); } }).catch(cause => { if (!controller.signal.aborted) setError(message(cause)); });
    return () => controller.abort();
  }, [open, boardId, filterRevision, before, scope]);
  useEffect(() => {
    if (!open || !selected) return;
    const controller = new AbortController();
    void assistantApi.historicalScenario(boardId, selected.revision, selected.scenario_id, controller.signal).then(result => { if (!controller.signal.aborted) setOriginal(result); }).catch(cause => { if (!controller.signal.aborted) setError(message(cause)); });
    return () => controller.abort();
  }, [open, boardId, selected]);

  function choose(value: HistoricalScenario) { setSelected(value); setReview(null); setReviewCursors([]); setAcknowledged(false); setSaved(null); setError(""); }
  async function preview(cursor?: string, stack: string[] = []) {
    if (!selected || busy || blocked) return;
    setBusy(true); setError(""); setAcknowledged(false);
    try {
      const context = await prepareContext();
      if (context.revision !== revision) throw new Error("The board changed. Review against its current saved revision.");
      const result = await rebindingApi.preview(boardId, selected.scenario_id, revision, cursor);
      setReview(result); setReviewCursors(stack);
    } catch (cause) { setError(message(cause)); setReview(null); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!selected || !activeReview?.review_token || !activeReview.can_rebind || !acknowledged || busy || blocked) return;
    setBusy(true); setError("");
    try {
      const context = await prepareContext();
      if (context.revision !== revision) throw new Error("The board changed. Review the current revision again.");
      const result = await rebindingApi.confirm(boardId, selected.scenario_id, revision, activeReview.review_token);
      setSaved(result); setAcknowledged(false); setRefresh(current => current+1); onSaved(result);
    } catch (cause) { setError(message(cause)); }
    finally { setBusy(false); }
  }

  return <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-analysis-dialog" aria-label="Reuse a saved scenario" onCancel={event => { if (busy) event.preventDefault(); }} onClose={onClose}>
    <button type="button" className="pcb-tool" disabled={busy} onClick={() => dialog.current?.close()}>Close scenario reuse</button><h2>Reuse a saved scenario</h2><p>Review an earlier case against saved revision {revision}, then explicitly acknowledge its applicability. Saving creates a separate immutable case and records the source; earlier inputs and solver results stay bound to their original revision.</p>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}{blocked ? <p role="alert" className="pcb-assistant-notice">Save or refresh the editor before reviewing and reusing a scenario.{knownRevision > revision ? ` The saved board is now revision ${knownRevision}.` : ""}</p> : null}
    <form onSubmit={event => { event.preventDefault(); const value = filter.trim() ? Number(filter) : undefined; if (value !== undefined && (!Number.isInteger(value) || value < 1 || value >= revision)) { setError("Choose an earlier positive revision or leave the filter empty."); return; } setFilterRevision(value); setCursors([]); setRefresh(current => current+1); setError(""); }}><label className="field">Source revision filter (empty shows all)<input type="number" min={1} max={Math.max(1, revision-1)} step={1} value={filter} onChange={event => setFilter(event.target.value)} disabled={busy} /></label><button type="submit" className="pcb-tool" disabled={busy}>Find saved scenarios</button></form>
    {loaded !== scope ? <p role="status">Loading saved scenario history…</p> : <><ul>{list?.scenarios.filter(row => row.revision < revision).map(row => <li key={row.scenario_id}><button type="button" className="pcb-tool" disabled={busy} aria-pressed={selected?.scenario_id === row.scenario_id} onClick={() => choose(row)}>Review {row.name} · revision {row.revision} · {row.scenario_id.slice(0, 8)}</button> · {row.spice_model_count} models · {row.component_count} component inputs · {row.trace_count} trace inputs</li>)}</ul>{!list?.scenarios.some(row => row.revision < revision) ? <p>No earlier scenarios on this history page.</p> : null}</>}
    <button type="button" className="pcb-tool" disabled={busy || loaded !== scope || !cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Previous scenarios</button><button type="button" className="pcb-tool" disabled={busy || loaded !== scope || !list?.next_cursor} onClick={() => { if (list?.next_cursor) setCursors(current => [...current, list.next_cursor!]); }}>Next scenarios</button>
    {selected ? <section aria-label="Scenario reuse review"><h3>{selected.name} · revision {selected.revision} → {revision}</h3>{activeOriginal ? <><OperatingInputs key={activeOriginal.scenario_id} scenario={activeOriginal} />{activeOriginal.inputs.spice ? <AssistantSpiceScenarioReview key={activeOriginal.scenario_id} contextLabel="Original scenario for reuse" scenario={activeOriginal} board={null} /> : null}<ScenarioReuseHistory key={activeOriginal.scenario_id} boardId={boardId} scenarioId={activeOriginal.scenario_id} active={open} /></> : <p role="status">Loading original assumptions…</p>}
      <button type="button" className="pcb-tool" disabled={busy || blocked || !activeOriginal} onClick={() => void preview()}>{busy ? "Reading saved revision…" : "Compare with current revision"}</button>
      {activeReview ? <><p>{activeReview.total_changes} changes affect the review. All numeric inputs and stable IDs will be copied exactly. Review the original assumptions and all relevant change pages before acknowledging.</p>{activeReview.limitations.map(value => <p key={value}>{value}</p>)}{activeReview.issues.length ? <div role="alert" className="pcb-assistant-error"><strong>Reuse is blocked</strong><ul>{activeReview.issues.map(value => <li key={value}>{value}</li>)}</ul><p>Correct the board or create a new reviewed scenario with valid bindings and coverage. Missing identities and replacement parts are never guessed.</p></div> : null}
        {activeReview.changes.length ? <div className="pcb-analysis-table" tabIndex={0} role="region" aria-label="Scenario revision changes"><table><thead><tr><th>Object / change</th><th>Original revision {activeReview.source_rev}</th><th>Current revision {activeReview.target_rev}</th></tr></thead><tbody>{activeReview.changes.map(row => <tr key={`${row.entity_type}:${row.id}:${row.field}`}><th scope="row">{row.label}<br />{fieldNames[row.field] ?? row.field}</th><td><pre>{JSON.stringify(row.before, null, 2)}</pre></td><td><pre>{JSON.stringify(row.after, null, 2)}</pre></td></tr>)}</tbody></table></div> : <p>No relevant geometry, identity or configuration changes were found. Operating and boundary assumptions still require your review.</p>}
        <p>Page {reviewCursors.length+1}{activeReview.complete ? " · final change page" : " · more changes remain"}</p><button type="button" className="pcb-tool" disabled={busy || !reviewCursors.length} onClick={() => { const stack = reviewCursors.slice(0, -1); void preview(stack.at(-1), stack); }}>Previous changes</button><button type="button" className="pcb-tool" disabled={busy || !activeReview.next_cursor} onClick={() => { if (activeReview.next_cursor) void preview(activeReview.next_cursor, [...reviewCursors, activeReview.next_cursor]); }}>Next changes</button>
        <label className="pcb-assistant-consent"><input type="checkbox" checked={acknowledged} disabled={busy || blocked || !activeReview.can_rebind || !!activeSaved} onChange={event => setAcknowledged(event.target.checked)} />I reviewed the changes and confirm that these explicit assumptions apply to revision {revision}.</label><button type="button" className="pcb-tool" disabled={busy || blocked || !acknowledged || !activeReview.can_rebind || !!activeSaved} onClick={() => void confirm()}>Save reviewed scenario for revision {revision}</button>
        <details><summary>Review identity</summary><p>Inputs {activeReview.input_sha256}</p><p>Review {activeReview.review_sha256}. The review expires after 15 minutes and becomes invalid if the source or current revision changes.</p></details>
      </> : null}
      {activeSaved ? <div role="status" className="pcb-assistant-notice"><p>Saved “{activeSaved.inputs.name}” for revision {activeSaved.expected_rev}. The original scenario remains unchanged.</p><p>Recorded acknowledgement {activeSaved.rebinding_id}</p><ScenarioReuseHistory key={activeSaved.scenario_id} boardId={boardId} scenarioId={activeSaved.scenario_id} active={open} /></div> : null}
    </section> : null}
  </dialog>;
}
