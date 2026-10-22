"use client";

import { useEffect, useState } from "react";
import { rebindingApi, type RebindingRecord } from "@/lib/assistant-rebinding-api";
const message = (cause: unknown) => cause instanceof Error ? cause.message : "Unable to read saved reviews.";

export function ScenarioReuseHistory({ boardId, scenarioId, active = true }: { boardId: string; scenarioId: string; active?: boolean }) {
  const [open, setOpen] = useState(false);
  const [records, setRecords] = useState<RebindingRecord[]>([]);
  const [cursors, setCursors] = useState<string[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState("");
  const cursor = cursors.at(-1);
  const scope = `${scenarioId}:${cursor ?? ""}`;
  useEffect(() => {
    if (!open || !active) return;
    const controller = new AbortController();
    void rebindingApi.history(boardId, scenarioId, cursor, controller.signal).then(result => { if (!controller.signal.aborted) { setRecords(result.records); setNext(result.next_cursor); setLoaded(scope); setError(""); } }).catch(cause => { if (!controller.signal.aborted) setError(message(cause)); });
    return () => controller.abort();
  }, [open, active, boardId, scenarioId, cursor, scope]);
  return <details onToggle={event => setOpen(event.currentTarget.open)}><summary>Saved review history</summary>{error ? <p role="alert">{error}</p> : null}{loaded !== scope ? <p role="status">Loading saved reviews…</p> : records.length ? <ul>{records.map(row => <li key={row.rebinding_id}>Revision {row.source_rev} → {row.target_rev}, acknowledged {new Date(row.created_at).toLocaleString()}<p>Source scenario {row.source_scenario_id}</p><p>Review {row.review_version} · {row.review_sha256}</p></li>)}</ul> : <p>No reuse acknowledgement was recorded for this scenario.</p>}<button type="button" className="pcb-tool" disabled={loaded !== scope || !cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Previous reviews</button><button type="button" className="pcb-tool" disabled={loaded !== scope || !next} onClick={() => { if (next) setCursors(current => [...current, next]); }}>Next reviews</button></details>;
}
