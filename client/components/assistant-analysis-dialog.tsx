"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { analysisApi } from "@/lib/assistant-analysis-api";
import { assistantApi } from "@/lib/assistant-api";
import type { AnalysisEvent, AnalysisJob, AnalysisRun, SavedScenario, ScenarioSummary, WaveformQuery, WaveformRepresentation, WaveformWindow } from "@/lib/assistant-analysis-contracts";
import type { SpiceBoardChoices } from "@/lib/assistant-spice-board";
import { ClientApiError } from "@/lib/client-api";
import { clearAssistantRecovery, readAssistantRecovery, removeAssistantRecovery, saveAssistantRecovery, type AssistantRecoveryRecord } from "@/lib/assistant-command-recovery";
import type { AssistantContext } from "./assistant-panel";
import type { AssistantEntityType } from "@/lib/assistant-contracts";
import { AssistantAnalysisRunForm } from "./assistant-analysis-run-form";
import { AssistantWaveformChart } from "./assistant-waveform-chart";
import { AssistantSolverDiagnostic } from "./assistant-solver-diagnostic";
import { ScenarioReuseHistory } from "./assistant-scenario-reuse-history";
import { AssistantSpiceScenarioReview } from "./assistant-spice-scenario-review";
import { engineeringNumber, formNumber } from "./assistant-analysis-fields";

type Props = { boardId: string; ownerId: string; revision: number; board: SpiceBoardChoices | null; open: boolean; dirty: boolean; disabled: boolean; preferredScenarioId: string | null; preferredJobId: string | null; prepareContext: () => Promise<AssistantContext>; onClose: () => void; onFocus: (type: AssistantEntityType, id: string, revision: number) => void };
const active = (job: AnalysisJob) => job.status === "pending" || job.status === "running";
const pause = (milliseconds: number, signal: AbortSignal) => new Promise<void>(resolve => {
  const finish = () => { clearTimeout(timer); signal.removeEventListener("abort", finish); resolve(); };
  const timer = setTimeout(finish, milliseconds);
  signal.addEventListener("abort", finish, { once: true });
  if (signal.aborted) finish();
});
const errorText = (cause: unknown) => cause instanceof ClientApiError && cause.status === 409 ? "The request conflicts with the saved revision or request identity. Refresh the board and review the scenario before retrying." : cause instanceof Error ? cause.message : "Unable to read the analysis.";

export function AssistantAnalysisDialog({ boardId, ownerId, revision, board, open, dirty, disabled, preferredScenarioId, preferredJobId, prepareContext, onClose, onFocus }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [page, setPage] = useState<{ jobs: AnalysisJob[]; next_cursor: string | null }>({ jobs: [], next_cursor: null });
  const [cursors, setCursors] = useState<string[]>([]);
  const [onlyCurrent, setOnlyCurrent] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [pollRefresh, setPollRefresh] = useState(0);
  const [jobId, setJobId] = useState("");
  const [detail, setDetail] = useState<AnalysisJob | null>(null);
  const [scenarios, setScenarios] = useState<ScenarioSummary[]>([]);
  const [scenarioId, setScenarioId] = useState("");
  const [scenario, setScenario] = useState<SavedScenario | null>(null);
  const [jobScenario, setJobScenario] = useState<SavedScenario | null>(null);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const [caseError, setCaseError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [windowQuery, setWindowQuery] = useState<WaveformQuery | null>(null);
  const [windowJobId, setWindowJobId] = useState("");
  const [windowError, setWindowError] = useState("");
  const [window, setWindow] = useState<WaveformWindow | null>(null);
  const [windowLoading, setWindowLoading] = useState(false);
  const [audit, setAudit] = useState<{ jobId: string; events: AnalysisEvent[]; complete: boolean } | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);
  const [pendingAnalysis, setPendingAnalysis] = useState<AssistantRecoveryRecord | null>(null);
  const [recoveryReady, setRecoveryReady] = useState(false);
  const [recoveryError, setRecoveryError] = useState("");
  const downloadAbort = useRef<AbortController | null>(null);
  const appliedScenario = useRef<string | null>(null);
  const appliedJob = useRef<string | null>(null);
  const [listScope, setListScope] = useState("");
  const job = detail?.job_id === jobId ? detail : null;
  const jobScenarioId = job?.scenario_id ?? "";
  const jobRevision = job?.rev ?? 0;
  const before = cursors.at(-1);
  const scopeKey = `${boardId}:${onlyCurrent ? revision : "all"}:${before ?? ""}:${refresh}`;

  useEffect(() => {
    const element = dialog.current;
    if (open && element && !element.open) element.showModal();
    if (!open && element?.open) element.close();
    if (!open) { downloadAbort.current?.abort(); appliedJob.current = null; }
  }, [open]);
  useEffect(() => () => downloadAbort.current?.abort(), []);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void analysisApi.list(boardId, { rev: onlyCurrent ? revision : undefined, before, signal: controller.signal }).then(history => {
      if (controller.signal.aborted) return;
        setPage(history); setListScope(scopeKey);
        if (preferredJobId && appliedJob.current !== preferredJobId) { appliedJob.current = preferredJobId; setJobId(preferredJobId); }
        else setJobId(current => current || history.jobs[0]?.job_id || "");
    }).catch(cause => { if (!controller.signal.aborted) setError(errorText(cause)); });
    return () => controller.abort();
  }, [open, boardId, revision, onlyCurrent, before, refresh, preferredJobId, scopeKey]);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void assistantApi.scenarios(boardId, revision, controller.signal).then(cases => {
      if (controller.signal.aborted) return;
        const saved = cases.data.scenarios.filter(row => row.has_spice);
        setScenarios(saved); setCaseError("");
        if (preferredScenarioId && appliedScenario.current !== preferredScenarioId && saved.some(row => row.scenario_id === preferredScenarioId)) { appliedScenario.current = preferredScenarioId; setScenarioId(preferredScenarioId); }
        else setScenarioId(current => saved.some(row => row.scenario_id === current) ? current : saved[0]?.scenario_id ?? "");
    }).catch(cause => { if (!controller.signal.aborted) setCaseError(errorText(cause)); });
    return () => controller.abort();
  }, [open, boardId, revision, refresh, preferredScenarioId]);
  useEffect(() => {
    if (!open || !scenarioId) return;
    const controller = new AbortController();
    void assistantApi.scenario(boardId, revision, scenarioId, controller.signal).then(value => { if (!controller.signal.aborted) { setScenario(value); setCaseError(""); } }).catch(cause => { if (!controller.signal.aborted) setCaseError(errorText(cause)); });
    return () => controller.abort();
  }, [open, boardId, revision, scenarioId, refresh]);
  useEffect(() => {
    if (!open || !jobScenarioId) return;
    const controller = new AbortController();
    void assistantApi.historicalScenario(boardId, jobRevision, jobScenarioId, controller.signal).then(value => { if (!controller.signal.aborted) setJobScenario(value); }).catch(cause => { if (!controller.signal.aborted) setError(`Saved input scenario: ${errorText(cause)}`); });
    return () => controller.abort();
  }, [open, boardId, jobScenarioId, jobRevision, refresh]);
  useEffect(() => {
    if (!open || !jobId) return;
    const controller = new AbortController();
    void (async () => {
      let failures = 0;
      while (!controller.signal.aborted) {
        if (document.visibilityState === "hidden") { await pause(2000, controller.signal); continue; }
        try {
          const value = await analysisApi.get(jobId, controller.signal);
          if (controller.signal.aborted) return;
          if (value.board_id !== boardId) throw new Error("This analysis does not belong to the open board.");
          setDetail(value); setReadError(""); failures = 0;
          setPage(current => ({ ...current, jobs: current.jobs.map(row => row.job_id === value.job_id ? { ...row, ...value, summary: {} } : row) }));
          if (!active(value)) return;
          await pause(2000, controller.signal);
        } catch (cause) {
          if (controller.signal.aborted) return;
          setReadError(errorText(cause)); failures++;
          if (failures >= 3 || cause instanceof ClientApiError && [401, 403, 404].includes(cause.status)) return;
          const retry = cause instanceof ClientApiError ? Number(cause.retryAfter) : 0;
          await pause(Math.max(2000, Math.min(60000, Number.isFinite(retry) && retry > 0 ? retry*1000 : 2000*2**failures)), controller.signal);
        }
      }
    })();
    return () => controller.abort();
  }, [open, boardId, jobId, pollRefresh]);
  useEffect(() => {
    if (!open || !jobId || windowJobId !== jobId || !windowQuery) return;
    const controller = new AbortController();
    const request = analysisApi.window(jobId, windowQuery, controller.signal);
    void request.then(value => {
      if (!controller.signal.aborted) {
        if (value.job_id !== jobId || value.signal_id !== windowQuery.signal_id || value.representation !== windowQuery.representation) throw new Error("The returned waveform does not match the requested job and signal.");
        setWindow(value); setWindowLoading(false);
      }
    }).catch(cause => { if (!controller.signal.aborted) { setWindowError(errorText(cause)); setWindowLoading(false); setPollRefresh(current => current+1); } });
    return () => controller.abort();
  }, [open, jobId, windowJobId, windowQuery]);

  function chooseJob(id: string) { setJobId(id); setWindowJobId(""); setWindowQuery(null); setWindow(null); setWindowError(""); setWindowLoading(false); setAudit(null); setError(""); setReadError(""); }
  async function run(input: AnalysisRun) {
    if (submitting || disabled || dirty || pendingAnalysis || !scenario || scenario.scenario_id !== scenarioId || Math.max(scenario.board_current_revision, jobScenario?.board_current_revision ?? revision) > revision) return;
    setSubmitting(true); setError("");
    try {
      const context = await prepareContext();
      if (context.revision !== revision || scenario.revision !== revision) throw new Error("The board changed. Review a scenario bound to the current saved revision.");
      const requestId = crypto.randomUUID();
      const saved = saveAssistantRecovery(globalThis.window.sessionStorage, ownerId, boardId, { kind: "analysis", key: "run", request_id: requestId, revision, input: { scenario_id: scenarioId, run: input } });
      setPendingAnalysis(saved.find(record => record.kind === "analysis" && record.key === "run") ?? null);
      const value = await analysisApi.create(boardId, revision, scenarioId, input, requestId);
      removeAssistantRecovery(globalThis.window.sessionStorage, ownerId, boardId, "analysis", "run"); setPendingAnalysis(null); chooseJob(value.job_id); setDetail(value); setCursors([]); setRefresh(current => current+1); setPollRefresh(current => current+1);
    } catch (cause) { setError(errorText(cause)); }
    finally { setSubmitting(false); }
  }
  async function retrySavedAnalysis() {
    if (!pendingAnalysis || pendingAnalysis.kind !== "analysis" || !pendingAnalysis.request_id || pendingAnalysis.revision === null || submitting || recoveryError) return;
    const requestId = pendingAnalysis.request_id;
    const input = pendingAnalysis.input as { scenario_id?: unknown; run?: unknown };
    if (typeof input.scenario_id !== "string" || !input.run || typeof input.run !== "object") { setRecoveryError("Saved analysis recovery is incomplete. Remove it before continuing."); return; }
    const scenarioId = input.scenario_id;
    const run = input.run as AnalysisRun;
    const expected = pendingAnalysis;
    setSubmitting(true); setError("");
    try {
      const saved = saveAssistantRecovery(globalThis.window.sessionStorage, ownerId, boardId, { kind: "analysis", key: "run", request_id: requestId, revision: expected.revision, input: expected.input });
      setPendingAnalysis(saved.find(record => record.kind === "analysis" && record.key === "run") ?? expected);
      const value = await analysisApi.create(boardId, expected.revision!, scenarioId, run, requestId);
      if (value.board_id !== boardId || value.rev !== expected.revision || value.scenario_id !== scenarioId || JSON.stringify(value.run) !== JSON.stringify(run)) throw new Error("The recovered analysis does not match the saved request.");
      removeAssistantRecovery(globalThis.window.sessionStorage, ownerId, boardId, "analysis", "run"); setPendingAnalysis(null); chooseJob(value.job_id); setDetail(value); setCursors([]); setRefresh(current => current+1); setPollRefresh(current => current+1);
    } catch (cause) { setError(errorText(cause)); }
    finally { setSubmitting(false); }
  }
  async function cancel() {
    if (!job || cancelling) return;
    setCancelling(true); setError("");
    try { setDetail(await analysisApi.cancel(job.job_id)); setPollRefresh(current => current+1); }
    catch (cause) { setError(errorText(cause)); }
    finally { setCancelling(false); }
  }
  async function download() {
    if (!job || downloading) return;
    const controller = new AbortController(); downloadAbort.current = controller;
    setDownloading(true); setError("");
    try {
      const blob = await analysisApi.download(job.job_id, controller.signal);
      if (controller.signal.aborted) return;
      const url = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = url; link.download = `analysis-${job.job_id}.json.gz`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (cause) { if (!controller.signal.aborted) { setError(errorText(cause)); setPollRefresh(current => current+1); } }
    finally { if (downloadAbort.current === controller) downloadAbort.current = null; setDownloading(false); }
  }
  async function loadAudit(more = false) {
    if (!job || auditLoading) return;
    setAuditLoading(true);
    try {
      const previous = more && audit?.jobId === job.job_id ? audit.events : [];
      const result = await analysisApi.events(job.job_id, previous.at(-1)?.sequence ?? 0);
      setAudit({ jobId: job.job_id, events: [...previous, ...result.events], complete: result.complete });
    } catch (cause) { setError(errorText(cause)); }
    finally { setAuditLoading(false); }
  }
  function waveform(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setWindowError("");
    try {
      const data = new FormData(event.currentTarget), start = formNumber(data, "start"), stop = formNumber(data, "stop"), points = formNumber(data, "max_points");
      const signal = String(data.get("signal_id") ?? "");
      if (!job?.summary.signals?.some(row => row.signal_id === signal) || start > stop || job.summary.axis?.scale === "log" && start <= 0 || !Number.isInteger(points) || points < 4 || points > 10000) throw new Error("Choose an actual signal, increasing finite bounds (positive on a log axis) and a point budget from 4 to 10000.");
      setWindow(null); setWindowJobId(job.job_id); setWindowLoading(true);
      setWindowQuery({ signal_id: signal, start, stop, max_points: points, representation: String(data.get("representation")) as WaveformRepresentation });
    } catch (cause) { setWindowJobId(jobId); setWindowError(errorText(cause)); }
  }
  const axis = job?.summary.axis;
  const signals = job?.summary.signals ?? [];
  const original = jobScenario?.scenario_id === jobScenarioId && jobScenario.revision === jobRevision ? jobScenario : null;
  const knownRevision = Math.max(revision, original?.board_current_revision ?? revision, scenario?.board_current_revision ?? revision);
  const focusable = !!job && job.rev === knownRevision && !dirty && !disabled;
  const windowBusy = windowJobId === jobId && windowLoading;

  useEffect(() => {
    const timer = globalThis.window.setTimeout(() => {
      try { setPendingAnalysis(readAssistantRecovery(globalThis.window.sessionStorage, ownerId, boardId).find(record => record.kind === "analysis" && record.key === "run") ?? null); }
      catch (cause) { setRecoveryError(errorText(cause)); }
      finally { setRecoveryReady(true); }
    }, 0);
    return () => globalThis.window.clearTimeout(timer);
  }, [ownerId, boardId]);

  return <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-analysis-dialog" aria-label="Engineering analyses" onCancel={event => { if (submitting) event.preventDefault(); }} onClose={onClose}>
    <button type="button" className="pcb-tool" disabled={submitting} onClick={() => dialog.current?.close()}>Close analyses</button><h2>Engineering analyses</h2><p>Results use immutable saved scenarios and revisions. Inference credentials and model-provider consent are not required for these deterministic runs.</p>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}{readError ? <p role="alert" className="pcb-assistant-error">Analysis status: {readError}. Use Refresh analyses to retry.</p> : null}{dirty || disabled ? <p className="pcb-assistant-notice">Finish saving or refreshing the board before starting a new analysis. Earlier results remain available for inspection.</p> : null}{caseError ? <p role="alert" className="pcb-assistant-notice">Scenario list: {caseError}</p> : null}
    {!recoveryReady ? <p role="status">Checking saved analysis requests…</p> : null}
    {recoveryError ? <div role="alert"><p className="pcb-assistant-error">{recoveryError}</p><button type="button" className="pcb-tool" onClick={() => { try { clearAssistantRecovery(globalThis.window.sessionStorage, ownerId, boardId); setPendingAnalysis(null); setRecoveryError(""); } catch (cause) { setRecoveryError(errorText(cause)); } }}>Remove invalid assistant recovery</button></div> : null}
    {pendingAnalysis ? <section className="pcb-assistant-notice" aria-label="Unconfirmed analysis request"><h3>Recover a saved analysis request</h3><p>This exact request may already have reached the server. Retrying with its original request ID returns the existing job when admitted, or submits that same request if it was not admitted.</p><p>Saved revision {pendingAnalysis.revision ?? "unknown"} · request {pendingAnalysis.request_id ?? "invalid"}</p><button type="button" className="pcb-tool" disabled={submitting || !recoveryReady || Boolean(recoveryError)} onClick={() => void retrySavedAnalysis()}>{submitting ? "Checking saved analysis…" : "Retry saved analysis"}</button><button type="button" className="pcb-tool" disabled={submitting} onClick={() => { if (!globalThis.window.confirm("Forget this local analysis request identity? A server job may already exist. Inspect analysis history before starting another run.")) return; try { removeAssistantRecovery(globalThis.window.sessionStorage, ownerId, boardId, "analysis", "run"); setPendingAnalysis(null); setError(""); } catch (cause) { setRecoveryError(errorText(cause)); } }}>Forget unresolved analysis identity</button></section> : null}
    {knownRevision > revision ? <p role="alert" className="pcb-assistant-notice">The saved board is now revision {knownRevision}. Refresh the editor before focusing objects or starting another run.</p> : null}
    <AssistantAnalysisRunForm scenarios={scenarios} scenarioId={scenarioId} onScenario={setScenarioId} scenario={scenario?.scenario_id === scenarioId && scenario.revision === revision ? scenario : null} board={dirty ? null : board} disabled={!recoveryReady || Boolean(recoveryError) || Boolean(pendingAnalysis) || disabled || dirty || knownRevision > revision} submitting={submitting} onRun={input => void run(input)} onError={setError} />
    <section aria-label="Analysis history"><h3>Saved analysis history</h3><label className="pcb-assistant-consent"><input type="checkbox" checked={onlyCurrent} onChange={event => { setOnlyCurrent(event.target.checked); setCursors([]); }} />Only saved revision {revision}</label><button type="button" className="pcb-tool" onClick={() => { setRefresh(current => current+1); setPollRefresh(current => current+1); setError(""); }}>Refresh analyses</button>
      {listScope !== scopeKey ? <p role="status">Loading analysis history...</p> : page.jobs.length ? <div className="pcb-analysis-table" tabIndex={0} role="region" aria-label="Saved analysis history table"><table><thead><tr><th>Created / revision</th><th>Analysis</th><th>Status</th><th>Result</th></tr></thead><tbody>{page.jobs.map(row => <tr key={row.job_id}><td>{new Date(row.created_at).toLocaleString()}<br />Revision {row.rev}</td><td>{row.run.analysis.kind.toUpperCase()}{row.cache_hit ? " · cache reused" : ""}</td><td>{row.status}{row.cancel_requested ? " · cancellation requested" : ""}</td><td><button type="button" className="pcb-tool" aria-pressed={jobId === row.job_id} onClick={() => chooseJob(row.job_id)}>Inspect {row.run.analysis.kind.toUpperCase()} {row.job_id.slice(0, 8)}</button></td></tr>)}</tbody></table></div> : <p>No analyses in this history scope.</p>}
      <div className="pcb-assistant-controls"><button type="button" className="pcb-tool" disabled={listScope !== scopeKey || !cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Newer analyses</button><button type="button" className="pcb-tool" disabled={listScope !== scopeKey || !page.next_cursor} onClick={() => { if (page.next_cursor) setCursors(current => [...current, page.next_cursor!]); }}>Older analyses</button></div>
    </section>
    {job ? <section key={job.job_id} className="pcb-analysis-result" aria-label="Selected analysis result"><h3>{job.run.analysis.kind.toUpperCase()} · revision {job.rev} · {job.status}</h3><p>Created {new Date(job.created_at).toLocaleString()} · attempt {job.attempts}/{job.max_attempts} · {engineeringNumber(job.compute_milliseconds/1000)} measured compute seconds{job.usage_uncertain_seconds ? ` · ${job.usage_uncertain_seconds} separately bounded uncertain seconds` : ""}{job.cache_hit ? " · reused an identical completed artifact" : ""}</p>{job.rev !== revision ? <p className="pcb-assistant-notice">Historical revision {job.rev}. These results do not describe the current board; board focus and new runs are unavailable for this earlier state.</p> : null}
      {active(job) ? <div role="status"><p>{job.cancel_requested ? "Cancellation requested; waiting for the worker to stop." : "Waiting for the actual solver result. No simulated values are available yet."}</p><button type="button" className="pcb-tool" disabled={job.cancel_requested || cancelling} onClick={() => void cancel()}>{cancelling ? "Requesting cancellation…" : "Cancel analysis"}</button></div> : null}
      {job.error_code ? <p role="alert" className="pcb-assistant-error">Analysis {job.status}: {job.error_code.replaceAll("_", " ")}. This run did not produce a successful simulated result.</p> : null}
      {windowJobId === job.job_id && windowError ? <p role="alert" className="pcb-assistant-error">Waveform: {windowError}</p> : null}{job.summary.warnings?.length ? <div className="pcb-assistant-limitations"><strong>Model and solver warnings</strong><ul>{job.summary.warnings.map((value, index) => <li key={index}>{value}</li>)}</ul></div> : null}
      {job.summary.limitations?.map((value, index) => <p key={index}>{value}</p>)}{original ? <AssistantSpiceScenarioReview key={original.scenario_id} contextLabel="Original model inputs for the selected analysis" scenario={original} board={!dirty && original.revision === revision ? board : null} signals={signals} reference={job.summary.circuit_reference} /> : <p>Original model inputs are not yet available for inspection.</p>}
      {job.status === "completed" && axis && signals.length ? <><p>{job.summary.solver} · {axis.samples} full samples · {axis.name} ({axis.unit}){job.summary.circuit_reference ? ` · reference ${job.summary.circuit_reference.label}` : ""}</p><div className="pcb-analysis-table" tabIndex={0} role="region" aria-label="Full-run signal summary"><table><thead><tr><th>Signal</th><th>Full-run minimum</th><th>Full-run maximum</th><th>Board</th></tr></thead><tbody>{signals.map(row => <tr key={row.signal_id}><th scope="row">{row.label ?? `${row.entity_type} ${row.id}`} ({row.unit}, {row.representation}){row.direction ? <p>{row.direction}</p> : null}</th><td>{engineeringNumber(row.summary.min.value)} {row.unit}</td><td>{engineeringNumber(row.summary.max.value)} {row.unit}</td><td><button type="button" className="pcb-tool" disabled={!focusable} onClick={() => onFocus(row.entity_type, row.id, job.rev)}>Focus {row.label ?? row.entity_type}</button></td></tr>)}</tbody></table></div>
        {job.artifact_available ? <><form key={job.job_id} onSubmit={waveform}><fieldset disabled={windowBusy}><legend>Waveform window</legend><label className="field">Waveform signal<select name="signal_id" defaultValue={signals[0].signal_id}>{signals.map(row => <option key={row.signal_id} value={row.signal_id}>{row.label ?? `${row.entity_type} ${row.id}`} ({row.unit})</option>)}</select></label><div className="pcb-assistant-scenario-grid"><label className="field">Window start ({axis.unit})<input name="start" type="number" step="any" required defaultValue={axis.start} /></label><label className="field">Window stop ({axis.unit})<input name="stop" type="number" step="any" required defaultValue={axis.stop} /></label><label className="field">Display point budget<input name="max_points" type="number" step={1} min={4} max={10000} required defaultValue={1000} /></label></div><label className="field">Waveform representation<select name="representation" defaultValue={job.run.analysis.kind === "ac" ? "magnitude" : "real"}><option value="real">Real</option>{job.run.analysis.kind === "ac" ? <><option value="imaginary">Imaginary</option><option value="magnitude">Magnitude</option><option value="phase_degrees">Wrapped phase (degrees)</option></> : null}</select></label><button type="submit" className="pcb-tool">{windowBusy ? "Loading waveform…" : "Load waveform window"}</button></fieldset></form>{windowBusy ? <><button type="button" className="pcb-tool" onClick={() => { setWindowQuery(null); setWindowLoading(false); }}>Cancel waveform read</button><p role="status">Reading full samples and computing the bounded window…</p></> : null}{windowJobId === job.job_id && window?.job_id === job.job_id && windowQuery?.signal_id === window.signal_id ? <AssistantWaveformChart window={window} /> : null}<button type="button" className="pcb-tool" disabled={downloading} onClick={() => void download()}>{downloading ? "Downloading artifact…" : "Download full analysis artifact"}</button></> : <p className="pcb-assistant-notice">The full artifact is unavailable. The retained summary remains valid; submit an explicit rerun with the same saved scenario to regenerate full data.</p>}
      </> : null}
      <ScenarioReuseHistory key={`reuse-${job.scenario_id}`} boardId={boardId} scenarioId={job.scenario_id} active={open} />
      {!active(job) && job.rev === revision ? <><button type="button" className="pcb-tool" disabled={disabled || dirty || knownRevision > revision} onClick={() => setScenarioId(job.scenario_id)}>Select this scenario</button><button type="button" className="pcb-tool" disabled={disabled || dirty || knownRevision > revision || submitting || scenarioId !== job.scenario_id || scenario?.scenario_id !== job.scenario_id} onClick={() => void run(job.run)}>Rerun selected analysis</button></> : null}
      <details><summary>Provenance and input identity</summary><p>Scenario {job.scenario_id}</p><p>Input SHA-256 {job.input_sha256}</p><pre>{JSON.stringify(job.summary.provenance ?? {}, null, 2)}</pre></details>
      <details onToggle={event => { if (event.currentTarget.open && audit?.jobId !== job.job_id) void loadAudit(); }}><summary>Analysis audit trail</summary>{auditLoading ? <p role="status">Loading audit events…</p> : null}{audit?.jobId === job.job_id ? <><ol>{audit.events.map(row => <li key={row.sequence}>{row.sequence} · {new Date(row.created_at).toLocaleString()} · {row.type.replaceAll("_", " ")}{row.type === "solver_diagnostics" ? <AssistantSolverDiagnostic value={row.payload.diagnostic} /> : null}<pre>{JSON.stringify(row.type === "solver_diagnostics" ? { ...row.payload, diagnostic: undefined } : row.payload, null, 2)}</pre></li>)}</ol><button type="button" className="pcb-tool" disabled={auditLoading} onClick={() => void loadAudit()}>Refresh audit trail</button>{!audit.complete ? <button type="button" className="pcb-tool" disabled={auditLoading} onClick={() => void loadAudit(true)}>More audit events</button> : null}</> : null}</details>
    </section> : jobId ? <p role="status">Loading selected analysis…</p> : null}
  </dialog>;
}
