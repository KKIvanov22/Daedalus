"use client";

import { useEffect, useState, type FormEvent } from "react";
import { assistantApi } from "@/lib/assistant-api";
import { analysisApi } from "@/lib/assistant-analysis-api";
import type { AnalysisRun, ScenarioSummary, SavedScenario, WaveformQuery, WaveformWindow } from "@/lib/assistant-analysis-contracts";
import type { EditReceipt, ProposalSpiceJobEvidence, ProposalSpicePair } from "@/lib/assistant-proposal-contracts";
import { editApi } from "@/lib/assistant-proposal-api";
import { clearAssistantRecovery, readAssistantRecovery, removeAssistantRecovery, saveAssistantRecovery, type AssistantRecoveryRecord } from "@/lib/assistant-command-recovery";
import { AssistantAnalysisRunForm } from "./assistant-analysis-run-form";
import { AssistantWaveformChart } from "./assistant-waveform-chart";
import { engineeringNumber, formNumber } from "./assistant-analysis-fields";

type Readiness = { hashes: string[]; pending: boolean };
const active = (pair: ProposalSpicePair) => pair.preview_status === "pending" || pair.preview_status === "running";
const wait = (signal: AbortSignal) => new Promise<void>(resolve => {
  const end = () => { clearTimeout(timer); signal.removeEventListener("abort", end); resolve(); };
  const timer = setTimeout(end, 2000);
  signal.addEventListener("abort", end, { once: true });
  if (signal.aborted) end();
});
const message = (cause: unknown) => cause instanceof Error ? cause.message : "Unable to inspect proposal SPICE results.";

export function EditProposalSpice({ receipt, ownerId, disabled, acknowledged, onAcknowledge, onReadiness, onStarted }: {
  receipt: EditReceipt;
  ownerId: string;
  disabled: boolean;
  acknowledged: string[];
  onAcknowledge: (hash: string, checked: boolean) => void;
  onReadiness: (value: Readiness) => void;
  onStarted: () => void;
}) {
  const [scenarios, setScenarios] = useState<ScenarioSummary[]>([]);
  const [scenarioId, setScenarioId] = useState("");
  const [scenario, setScenario] = useState<SavedScenario | null>(null);
  const [pairs, setPairs] = useState<ProposalSpicePair[]>([]);
  const [maxPairs, setMaxPairs] = useState(1);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [scenarioRefresh, setScenarioRefresh] = useState(0);
  const [pairRefresh, setPairRefresh] = useState(0);
  const [pendingAttempt, setPendingAttempt] = useState<AssistantRecoveryRecord | null>(null);
  const [recoveryReady, setRecoveryReady] = useState(false);
  const [recoveryError, setRecoveryError] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => {
      try { setPendingAttempt(readAssistantRecovery(window.sessionStorage, ownerId, receipt.board_id).find(record => record.kind === "proposal_spice" && record.key === receipt.proposal_id) ?? null); }
      catch (cause) { setRecoveryError(message(cause)); }
      finally { setRecoveryReady(true); }
    }, 0);
    return () => window.clearTimeout(timer);
  }, [ownerId, receipt.board_id, receipt.proposal_id]);

  useEffect(() => {
    const controller = new AbortController();
    void assistantApi.scenarios(receipt.board_id, receipt.base_revision, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      const saved = value.data.scenarios.filter(row => row.has_spice);
      setScenarios(saved);
      setScenarioId(current => saved.some(row => row.scenario_id === current) ? current : saved[0]?.scenario_id ?? "");
      setError("");
    }).catch(cause => {
      if (!controller.signal.aborted) setError(message(cause));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [receipt.board_id, receipt.base_revision, scenarioRefresh]);

  useEffect(() => {
    if (!scenarioId) return;
    const controller = new AbortController();
    void assistantApi.scenario(receipt.board_id, receipt.base_revision, scenarioId, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      if (value.scenario_id !== scenarioId || value.revision !== receipt.base_revision || value.board_current_revision !== receipt.base_revision) {
        throw new Error("The selected SPICE scenario is not bound to the exact current proposal base.");
      }
      setScenario(value);
      setError("");
    }).catch(cause => {
      if (!controller.signal.aborted) { setScenario(null); setError(message(cause)); }
    });
    return () => controller.abort();
  }, [receipt.board_id, receipt.base_revision, scenarioId, scenarioRefresh]);

  useEffect(() => {
    const controller = new AbortController();
    let failures = 0;
    void (async () => {
      while (!controller.signal.aborted) {
        if (document.visibilityState === "hidden") { await wait(controller.signal); continue; }
        try {
          const page = await editApi.spicePairs(receipt.proposal_id, controller.signal);
          if (controller.signal.aborted) return;
          if (page.proposal_id !== receipt.proposal_id || page.payload_sha256 !== receipt.payload_sha256 || !Array.isArray(page.pairs) || page.pairs.length > 8 || page.max_pairs < 1 || page.max_pairs > 8) {
            throw new Error("Paired SPICE records do not match this immutable proposal.");
          }
          if (page.pairs.some(pair => pair.proposal_id !== receipt.proposal_id || pair.payload_sha256 !== receipt.payload_sha256 || pair.preview_evidence && pair.preview_evidence.pair_id !== pair.pair_id)) {
            throw new Error("A SPICE result belongs to another proposal or payload.");
          }
          setPairs(page.pairs);
          setMaxPairs(page.max_pairs);
          if (pendingAttempt?.request_id) {
            const recovered = page.pairs.find(pair => pair.client_request_id === pendingAttempt.request_id);
            if (recovered) {
              const input = pendingAttempt.input as { proposal_id?: unknown; payload_sha256?: unknown; scenario_id?: unknown; run?: unknown };
              if (input.proposal_id !== receipt.proposal_id || input.payload_sha256 !== receipt.payload_sha256 || input.scenario_id !== recovered.scenario_id || JSON.stringify(input.run) !== JSON.stringify(recovered.run)) throw new Error("The recovered comparison differs from its saved proposal request.");
              removeAssistantRecovery(window.sessionStorage, ownerId, receipt.board_id, "proposal_spice", receipt.proposal_id); setPendingAttempt(null);
            }
          }
          setError("");
          failures = 0;
          const hashes = page.pairs.flatMap(pair => pair.preview_result_sha256 ? [pair.preview_result_sha256] : []);
          const pending = page.pairs.some(pair => !pair.preview_result_sha256);
          onReadiness({ hashes, pending });
          if (!pending) return;
        } catch (cause) {
          if (controller.signal.aborted) return;
          setError(message(cause));
          if (++failures >= 3) return;
        }
        await wait(controller.signal);
      }
    })();
    return () => controller.abort();
  }, [receipt.proposal_id, receipt.payload_sha256, receipt.board_id, pairRefresh, onReadiness, pendingAttempt, ownerId]);

  async function run(value: AnalysisRun) {
    if (disabled || submitting || pendingAttempt || !recoveryReady || recoveryError || !scenario || scenario.scenario_id !== scenarioId || pairs.length >= maxPairs) return;
    setSubmitting(true);
    setError("");
    try {
      const requestId = crypto.randomUUID();
      const saved = saveAssistantRecovery(window.sessionStorage, ownerId, receipt.board_id, { kind: "proposal_spice", key: receipt.proposal_id, request_id: requestId, revision: receipt.base_revision, input: { proposal_id: receipt.proposal_id, payload_sha256: receipt.payload_sha256, scenario_id: scenarioId, run: value } });
      setPendingAttempt(saved.find(record => record.kind === "proposal_spice" && record.key === receipt.proposal_id) ?? null);
      const pair = await editApi.runSpice(receipt, scenarioId, value, requestId, new AbortController().signal);
      if (pair.proposal_id !== receipt.proposal_id || pair.payload_sha256 !== receipt.payload_sha256 || pair.scenario_id !== scenarioId) {
        throw new Error("The admitted solver comparison differs from this request.");
      }
      removeAssistantRecovery(window.sessionStorage, ownerId, receipt.board_id, "proposal_spice", receipt.proposal_id); setPendingAttempt(null);
      onStarted();
      setPairs(current => current.some(item => item.pair_id === pair.pair_id) ? current : [...current, pair]);
      setPairRefresh(current => current + 1);
    } catch (cause) {
      setError(message(cause));
    } finally {
      setSubmitting(false);
    }
  }

  async function retrySavedAttempt() {
    if (!pendingAttempt?.request_id || pendingAttempt.revision !== receipt.base_revision || submitting || recoveryError) return;
    const input = pendingAttempt.input as { proposal_id?: unknown; payload_sha256?: unknown; scenario_id?: unknown; run?: unknown };
    if (input.proposal_id !== receipt.proposal_id || input.payload_sha256 !== receipt.payload_sha256 || typeof input.scenario_id !== "string" || !input.run || typeof input.run !== "object") { setRecoveryError("Saved proposal comparison recovery does not match this proposal. Remove it before continuing."); return; }
    const requestId = pendingAttempt.request_id, scenario = input.scenario_id, run = input.run as AnalysisRun;
    setSubmitting(true); setError("");
    try {
      const saved = saveAssistantRecovery(window.sessionStorage, ownerId, receipt.board_id, { kind: "proposal_spice", key: receipt.proposal_id, request_id: requestId, revision: receipt.base_revision, input: pendingAttempt.input });
      setPendingAttempt(saved.find(record => record.kind === "proposal_spice" && record.key === receipt.proposal_id) ?? pendingAttempt);
      const pair = await editApi.runSpice(receipt, scenario, run, requestId, new AbortController().signal);
      if (pair.proposal_id !== receipt.proposal_id || pair.payload_sha256 !== receipt.payload_sha256 || pair.scenario_id !== scenario || JSON.stringify(pair.run) !== JSON.stringify(run)) throw new Error("The recovered comparison does not match the saved proposal request.");
      removeAssistantRecovery(window.sessionStorage, ownerId, receipt.board_id, "proposal_spice", receipt.proposal_id); setPendingAttempt(null); onStarted();
      setPairs(current => current.some(item => item.pair_id === pair.pair_id) ? current : [...current, pair]); setPairRefresh(current => current + 1);
    } catch (cause) { setError(message(cause)); }
    finally { setSubmitting(false); }
  }

  async function cancel(pairId: string) {
    try {
      setError("");
      await editApi.cancelSpice(receipt.proposal_id, pairId, new AbortController().signal);
      setPairRefresh(current => current + 1);
    } catch (cause) {
      setError(message(cause));
    }
  }

  function refresh() {
    setLoading(true);
    setScenarioRefresh(current => current + 1);
    setPairRefresh(current => current + 1);
  }

  return <section className="pcb-analysis-result" aria-label="Proposal-bound SPICE comparison">
    <h4>Run a real SPICE comparison</h4>
    <p>The initial preview marked SPICE as not run. You can queue the actual isolated solver against the exact saved base and hypothetical preview. Both phases use the same explicitly saved primitive models and source assumptions. Unsupported or missing model coverage is reported as an error. Solver outputs are not measurements or verified device ratings.</p>
    {!recoveryReady ? <p role="status">Checking saved proposal comparisons…</p> : null}
    {recoveryError ? <div role="alert"><p className="pcb-assistant-error">{recoveryError}</p><button type="button" className="pcb-tool" onClick={() => { try { clearAssistantRecovery(window.sessionStorage, ownerId, receipt.board_id); setPendingAttempt(null); setRecoveryError(""); } catch (cause) { setRecoveryError(message(cause)); } }}>Remove invalid assistant recovery</button></div> : null}
    {pendingAttempt ? <section className="pcb-assistant-notice" aria-label="Unconfirmed proposal comparison"><h5>Recover a saved comparison</h5><p>This exact request may already have reserved the paired solver jobs. Retry it with its original request ID to recover the same comparison.</p><button type="button" className="pcb-tool" disabled={disabled || submitting || !recoveryReady || Boolean(recoveryError)} onClick={() => void retrySavedAttempt()}>{submitting ? "Checking saved comparison…" : "Retry saved comparison"}</button><button type="button" className="pcb-tool" disabled={submitting} onClick={() => { if (!window.confirm("Forget this local comparison request? If the server admitted it, both solver jobs may continue. Inspect this proposal before starting another comparison.")) return; try { removeAssistantRecovery(window.sessionStorage, ownerId, receipt.board_id, "proposal_spice", receipt.proposal_id); setPendingAttempt(null); } catch (cause) { setRecoveryError(message(cause)); } }}>Forget unresolved request identity</button></section> : null}
    {error ? <div><p role="alert" className="pcb-assistant-error">{error}</p><button type="button" className="pcb-tool" disabled={disabled || submitting} onClick={refresh}>Refresh SPICE scenarios and comparisons</button></div> : null}
    {loading ? <p role="status">Loading exact-revision SPICE scenarios…</p> : null}
    {!loading && !scenarios.length ? <p>No explicit SPICE scenario is saved for proposal base revision {receipt.base_revision}. Save a model scenario for that exact revision, then reopen the proposal.</p> : null}
    {scenarios.length ? <AssistantAnalysisRunForm scenarios={scenarios} scenarioId={scenarioId} onScenario={value => { setScenarioId(value); setScenario(null); }} scenario={scenario?.scenario_id === scenarioId ? scenario : null} board={null} disabled={!recoveryReady || Boolean(recoveryError) || Boolean(pendingAttempt) || disabled || submitting || pairs.length >= maxPairs} submitting={submitting} onRun={value => void run(value)} onError={setError} /> : null}
    {pairs.length >= maxPairs ? <p role="status">This proposal has reached its paired-run limit ({maxPairs}). Each comparison reserves two bounded solver jobs.</p> : null}
    {pairs.map(pair => <article key={pair.pair_id} className="pcb-analysis-result" aria-label={`SPICE comparison ${pair.pair_id}`}>
      <h5>Baseline and hypothetical preview · {pair.run.analysis.kind.toUpperCase()}</h5>
      <p>Scenario {pair.scenario_id} · input SHA-256 <code>{pair.scenario_sha256}</code> · comparison {pair.preview_status}</p>
      <SpiceJob value={pair.baseline} title="Actual saved baseline solve" run={pair.run} />
      <SpiceJob value={pair.proposed} title="Actual hypothetical preview solve" run={pair.run} />
      {pair.preview_evidence ? <details>
        <summary>Immutable solver comparison evidence</summary>
        <p>Evidence SHA-256 <code>{pair.preview_result_sha256}</code></p>
        <p>Base snapshot SHA-256 <code>{pair.preview_evidence.base_sha256}</code></p>
        <p>Hypothetical snapshot SHA-256 <code>{pair.preview_evidence.preview_sha256}</code></p>
        <p>Baseline input SHA-256 <code>{pair.preview_evidence.baseline.input_sha256}</code></p>
        <p>Proposed input SHA-256 <code>{pair.preview_evidence.proposed.input_sha256}</code></p>
      </details> : active(pair) ? <div role="status">
        <p>Waiting for the separate solver worker; no numeric result is available until it completes.</p>
        <button type="button" className="pcb-tool" disabled={disabled} onClick={() => void cancel(pair.pair_id)}>Cancel both solver phases</button>
      </div> : <p role="alert">Both phases terminated without retained comparison evidence. Refresh before continuing.</p>}
      {pair.preview_evidence ? <label className="pcb-assistant-consent"><input type="checkbox" aria-label={`Acknowledge SPICE comparison ${pair.pair_id}`} checked={acknowledged.includes(pair.preview_result_sha256!)} disabled={disabled} onChange={event => onAcknowledge(pair.preview_result_sha256!, event.target.checked)} />I reviewed both actual solver outcomes, model assumptions, warnings, failures and snapshot/input hashes.</label> : null}
      {pair.post_commit ? <><h5>Actual committed saved-revision solve · {pair.post_commit.status}</h5><SpiceJob value={pair.post_commit} title="Independent post-commit solver result" run={pair.run} />{pair.post_commit_evidence ? <p>Post-commit evidence SHA-256 <code>{pair.post_result_sha256}</code> · committed snapshot <code>{pair.post_commit_evidence.committed_sha256}</code></p> : null}</> : null}
    </article>)}
  </section>;
}

function SpiceJob({ value, title, run }: { value: ProposalSpiceJobEvidence; title: string; run: AnalysisRun }) {
  const summary = value.summary, axis = summary.axis, signals = summary.signals ?? [];
  const [selection, setSelection] = useState("");
  const [wave, setWave] = useState<WaveformWindow | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const selectedSignal = signals.some(row => row.signal_id === selection) ? selection : signals[0]?.signal_id ?? "";

  async function read(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!axis || !selectedSignal) return;
    const data = new FormData(event.currentTarget);
    try {
      const start = formNumber(data, "start"), stop = formNumber(data, "stop"), points = formNumber(data, "max_points");
      if (start > stop || axis.scale === "log" && start <= 0 || !Number.isInteger(points) || points < 4 || points > 10000 || !signals.some(row => row.signal_id === selectedSignal)) {
        throw new Error("Choose an actual signal, ordered finite bounds and 4 to 10000 points.");
      }
      const query = { signal_id: selectedSignal, start, stop, max_points: points, representation: (run.analysis.kind === "ac" ? "magnitude" : "real") as WaveformQuery["representation"] };
      setLoading(true);
      setError("");
      const result = await analysisApi.window(value.job_id, query);
      if (result.job_id !== value.job_id || result.signal_id !== selectedSignal) throw new Error("Waveform response binding differs from the selected solver job.");
      setWave(result);
    } catch (cause) {
      setError(message(cause));
    } finally {
      setLoading(false);
    }
  }

  async function download() {
    try {
      const blob = await analysisApi.download(value.job_id), url = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = url;
      link.download = `analysis-${value.job_id}.json.gz`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (cause) {
      setError(message(cause));
    }
  }

  return <section aria-label={title}>
    <h5>{title} · {value.status}</h5>
    <p>Job {value.job_id} · snapshot SHA-256 <code>{value.target_snapshot_sha256}</code> · input SHA-256 <code>{value.input_sha256}</code></p>
    {value.error_code ? <p role="alert" className="pcb-assistant-error">Solver outcome: {value.error_code.replaceAll("_", " ")}. No successful output is claimed.</p> : null}
    {value.status === "completed" && axis ? <>
      <p>{summary.solver} · {axis.samples} full samples · {axis.name} ({axis.unit})</p>
      {summary.warnings?.length ? <div className="pcb-assistant-notice"><strong>Solver warnings</strong><ul>{summary.warnings.map((row, index) => <li key={index}>{row}</li>)}</ul></div> : null}
      <div className="pcb-analysis-table" role="region" tabIndex={0} aria-label={`${title} output summary`}><table><thead><tr><th>Signal</th><th>Minimum</th><th>Maximum</th></tr></thead><tbody>{signals.map(signal => <tr key={signal.signal_id}><th scope="row">{signal.label ?? signal.signal_id} ({signal.unit})</th><td>{engineeringNumber(signal.summary.min.value)} {signal.unit}</td><td>{engineeringNumber(signal.summary.max.value)} {signal.unit}</td></tr>)}</tbody></table></div>
      {value.artifact_sha256 ? <>
        <form onSubmit={event => void read(event)}><fieldset disabled={loading}><legend>Bounded waveform window</legend>
          <label className="field">Signal<select value={selectedSignal} onChange={event => { setSelection(event.target.value); setWave(null); }}>{signals.map(signal => <option key={signal.signal_id} value={signal.signal_id}>{signal.label ?? signal.signal_id} ({signal.unit})</option>)}</select></label>
          <div className="pcb-assistant-scenario-grid"><label className="field">Start ({axis.unit})<input name="start" type="number" step="any" required defaultValue={axis.start} /></label><label className="field">Stop ({axis.unit})<input name="stop" type="number" step="any" required defaultValue={axis.stop} /></label><label className="field">Points<input name="max_points" type="number" min={4} max={10000} step={1} defaultValue={1000} /></label></div>
          <button type="submit" className="pcb-tool">{loading ? "Loading waveform…" : "Read waveform window"}</button>
        </fieldset></form>
        {error ? <p role="alert">{error}</p> : null}
        {wave ? <AssistantWaveformChart window={wave} /> : null}
        <button type="button" className="pcb-tool" onClick={() => void download()}>Download full private solver artifact</button>
      </> : <p>The full waveform artifact is unavailable; only the retained summary is available.</p>}
    </> : value.status === "pending" || value.status === "running" ? <p role="status">Waiting for the actual isolated SPICE solver. No values have been generated yet.</p> : null}
    <details><summary>Runtime provenance</summary><dl className="pcb-document-facts"><dt>Input SHA-256</dt><dd>{value.input_sha256}</dd><dt>Snapshot SHA-256</dt><dd>{value.target_snapshot_sha256}</dd><dt>Snapshot revision ID</dt><dd>{value.target_revision_id ?? "Hypothetical preview; no saved revision ID exists"}</dd><dt>Cache hit</dt><dd>{String(value.cache_hit)}</dd><dt>Measured solver milliseconds</dt><dd>{value.compute_milliseconds}</dd><dt>Uncertain usage seconds</dt><dd>{value.usage_uncertain_seconds}</dd><dt>Artifact SHA-256</dt><dd>{value.artifact_sha256 ?? "No artifact"}</dd></dl><pre>{JSON.stringify(summary.provenance ?? {}, null, 2)}</pre></details>
  </section>;
}

export function EditCommittedSpice({ pairs }: { pairs: ProposalSpicePair[] }) {
  if (!pairs.length) return null;
  return <section aria-label="Saved transaction SPICE evidence" className="pcb-analysis-result"><h4>Saved SPICE review and independent reruns</h4>
    <p>These retained comparisons are bound to the transaction audit. The committed-revision results came from new solver jobs on the actual saved snapshot.</p>
    {pairs.map(pair => <article key={pair.pair_id} className="pcb-analysis-result">
      <h5>Approved comparison · {pair.preview_result_sha256}</h5>
      {pair.preview_evidence ? <p>Base <code>{pair.preview_evidence.base_sha256}</code> · hypothetical preview <code>{pair.preview_evidence.preview_sha256}</code> · scenario <code>{pair.preview_evidence.scenario_sha256}</code></p> : <p role="alert">Approved comparison evidence is unavailable.</p>}
      <SpiceJob value={pair.baseline} title="Actual saved baseline solve" run={pair.run} />
      <SpiceJob value={pair.proposed} title="Actual hypothetical preview solve" run={pair.run} />
      {pair.post_commit ? <><h5>Independent saved-revision rerun · {pair.post_result_sha256 ?? pair.post_commit.status}</h5><SpiceJob value={pair.post_commit} title="Actual committed revision solve" run={pair.run} />{pair.post_commit_evidence ? <p>Committed snapshot <code>{pair.post_commit_evidence.committed_sha256}</code> · acknowledged comparison <code>{pair.post_commit_evidence.approved_comparison_sha256}</code></p> : null}</> : <p role="status">The transaction has no committed-revision SPICE job.</p>}
    </article>)}
  </section>;
}
