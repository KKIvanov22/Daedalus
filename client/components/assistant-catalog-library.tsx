"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { catalogApi } from "@/lib/assistant-catalog-api";
import { withdrawalReason } from "@/lib/assistant-catalog-integrity";
import type { CatalogHistory, CatalogPage, CatalogPart, CatalogResponse, CatalogSnapshot, WithdrawalIntent, CatalogReviewSeed } from "@/lib/assistant-catalog-contracts";
import { copyCatalogReview, newCatalogReview } from "@/lib/assistant-catalog-draft";
import dynamic from "next/dynamic";
import { ClientApiError } from "@/lib/client-api";
import { CatalogRecordView } from "./assistant-catalog-record";
const SubmissionRecovery = dynamic(() => import("./assistant-catalog-recovery").then(module => module.CatalogSubmissionRecovery), { ssr:false });
const ReviewEditor = dynamic(() => import("./assistant-catalog-review-editor").then(module => module.CatalogReviewEditor), { ssr:false });
const ComparisonPanel = dynamic(() => import("./assistant-catalog-compare").then(module => module.CatalogComparisonPanel), { ssr:false });
const OptimizationPanel = dynamic(() => import("./assistant-catalog-optimization").then(module => module.CatalogOptimizationPanel), { ssr:false });
const SearchPanel = dynamic(() => import("./assistant-catalog-search").then(module => module.CatalogSearchPanel), { ssr:false });
const LookupPanel = dynamic(() => import("./assistant-catalog-lookup").then(module => module.CatalogLookupPanel), { ssr:false });

const message = (cause: unknown) => cause instanceof Error ? cause.message : "Unable to inspect the component catalog.";
const time = (value: string) => new Date(value).toLocaleString();
const pause = (signal: AbortSignal) => new Promise<void>(resolve => {
  const finish = () => { clearTimeout(timer); signal.removeEventListener("abort", finish); resolve(); };
  const timer = setTimeout(finish, 8000); signal.addEventListener("abort", finish, { once: true });
  if (signal.aborted) finish();
});
type Selection = { partId: string; revisionId: string; sha256?:string; projectId?:string };
export type PreferredCatalogRecord = Selection & {requestId:string};

export function AssistantCatalogLibrary({ boardId, open, onClose, preferredRecord }: { boardId: string; open: boolean; onClose: () => void; preferredRecord?:PreferredCatalogRecord|null }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const appliedPreferred=useRef<string|null>(null);
  const [filter, setFilter] = useState<"all" | "reviewed" | "withdrawn">("all");
  const [cursors, setCursors] = useState<string[]>([]), [refresh, setRefresh] = useState(0);
  const [snapshot, setSnapshot] = useState<{ scope: string; page: CatalogPage } | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [error, setError] = useState<{ scope: string; message: string } | null>(null);
  const [intents, setIntents] = useState<Map<string, WithdrawalIntent>>(() => new Map());
  const [notice, setNotice] = useState("");
  const [recoveryRefresh,setRecoveryRefresh]=useState(0),[recoveryPending,setRecoveryPending]=useState(true);
  const [draft, setDraft] = useState<CatalogReviewSeed | null>(null);
  const [confirmedPart, setConfirmedPart] = useState<CatalogPart | null>(null);
  const [comparisonOpen,setComparisonOpen] = useState(false),[comparisonInitialized,setComparisonInitialized] = useState(false);
  const [optimizationOpen,setOptimizationOpen] = useState(false),[optimizationInitialized,setOptimizationInitialized] = useState(false);
  const [searchOpen,setSearchOpen] = useState(false),[searchInitialized,setSearchInitialized] = useState(false);
  const [lookupOpen,setLookupOpen] = useState(false),[lookupInitialized,setLookupInitialized] = useState(false);
  const before = cursors.at(-1), scope = JSON.stringify([filter, before]);
  const page = snapshot?.scope === scope ? snapshot.page : null;
  const currentError = error?.scope === scope ? error.message : "";
  function saveIntent(id: string, intent: WithdrawalIntent | null) {
    setRecoveryRefresh(value=>value+1);
    setIntents(current => { const next = new Map(current); if (intent) next.set(id, intent); else next.delete(id); return next; });
  }
  useEffect(() => {
    if (open) { if (!dialog.current?.open) dialog.current?.showModal(); }
    else dialog.current?.close();
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void catalogApi.list(boardId, filter, before, controller.signal).then(result => {
      if (!controller.signal.aborted) {
        setSnapshot({ scope, page: result }); setError(null);
        if(preferredRecord && appliedPreferred.current !== preferredRecord.requestId) {
          appliedPreferred.current=preferredRecord.requestId;setSelection(preferredRecord);setNotice("");
          window.requestAnimationFrame(() => {const heading=document.getElementById("catalog-record-heading") ?? document.getElementById("catalog-part-heading");heading?.focus();heading?.scrollIntoView({block:"start"});});
        }
      }
    }).catch(cause => { if (!controller.signal.aborted) setError({ scope, message: message(cause) }); });
    return () => controller.abort();
  }, [boardId, filter, before, scope, refresh, open,preferredRecord]);
  function recorded(result: CatalogResponse, kind = "Withdrawal") {
    setRecoveryRefresh(value=>value+1);
    setConfirmedPart(result.part);
    setSelection({ partId: result.part.part_id, revisionId: result.revision.revision_id,sha256:result.revision.record_sha256,projectId:result.part.project_id }); setRefresh(value => value+1);
    setNotice(`${kind} recorded as version ${result.revision.version}.${result.is_current ? "" : " A later review is current."}`);
  }
  function inspect(partId: string, revisionId: string, sha256?:string, projectId?:string) {
    const alreadySelected = selection?.partId === partId && selection.revisionId === revisionId;
    setSelection({partId,revisionId,sha256,projectId});setNotice("");
    window.requestAnimationFrame(() => {
      const heading = (alreadySelected ? document.getElementById("catalog-record-heading") : null) ?? document.getElementById("catalog-part-heading");
      heading?.focus();heading?.scrollIntoView({block:"start"});
    });
  }
  return <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-analysis-dialog pcb-document-library pcb-catalog-library" aria-labelledby="catalog-library-heading" onClose={onClose}>
    <button type="button" className="pcb-tool" onClick={() => dialog.current?.close()} autoFocus>Close component catalog</button>
    <h2 id="catalog-library-heading">Project component catalog</h2>
    <p>Exact part identities and human-reviewed source claims, shared across this project’s boards. A catalog entry does not bind a part to a board component or certify a design.</p>
    {open?<SubmissionRecovery boardId={boardId} active={open} refresh={recoveryRefresh} disabled={Boolean(draft)||intents.size>0} onRecorded={recorded} onPending={setRecoveryPending}/>:null}
    <button type="button" className="pcb-tool" aria-expanded={comparisonOpen} onClick={()=>{setComparisonInitialized(true);setComparisonOpen(value=>!value);}}>{comparisonOpen?"Hide source comparison":"Compare catalog reviews"}</button>
    {comparisonInitialized?<ComparisonPanel boardId={boardId} active={open&&comparisonOpen} onInspect={inspect}/>:null}
    <button type="button" className="pcb-tool" aria-expanded={optimizationOpen} onClick={()=>{setOptimizationInitialized(true);setOptimizationOpen(value=>!value);}}>{optimizationOpen?"Hide alternative optimization":"Evaluate alternatives across conditions"}</button>
    {optimizationInitialized?<OptimizationPanel boardId={boardId} active={open&&optimizationOpen} onInspect={inspect}/>:null}
    <button type="button" className="pcb-tool" aria-expanded={searchOpen} onClick={() => {setSearchInitialized(true);setSearchOpen(value => !value);}}>{searchOpen ? "Hide constraint search" : "Search catalog by constraints"}</button>
    {searchInitialized ? <SearchPanel boardId={boardId} active={open && searchOpen} onInspect={inspect} /> : null}
    <button type="button" className="pcb-tool" aria-expanded={lookupOpen} onClick={() => {setLookupInitialized(true);setLookupOpen(value => !value);}}>{lookupOpen ? "Hide specification lookup" : "Find catalog specifications"}</button>
    {lookupInitialized ? <LookupPanel boardId={boardId} active={open && lookupOpen} onInspect={inspect} /> : null}
    <button type="button" className="pcb-tool" disabled={Boolean(draft)||recoveryPending} onClick={() => { setDraft(newCatalogReview()); setNotice(""); }}>Author new part review</button>
    {draft ? <ReviewEditor boardId={boardId} active={open} seed={draft} onPrepared={()=>setRecoveryRefresh(value=>value+1)} onDiscard={() => setDraft(null)} onPublished={result => { setDraft(null); recorded(result,"Review"); }} onInspect={inspect} /> : null}
    <section aria-labelledby="catalog-parts-heading"><h3 id="catalog-parts-heading">Catalog parts</h3>
      <label className="field">Catalog state<select value={filter} onChange={event => { setFilter(event.target.value as typeof filter); setCursors([]); }}><option value="all">All states</option><option value="reviewed">Reviewed</option><option value="withdrawn">Withdrawn</option></select></label>
      <div className="pcb-document-controls"><button type="button" className="pcb-tool" onClick={() => setRefresh(value => value+1)}>Refresh catalog</button><button type="button" className="pcb-tool" disabled={!cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Newer parts</button><button type="button" className="pcb-tool" disabled={!page?.next_cursor} onClick={() => { if (page?.next_cursor) setCursors(current => [...current, page.next_cursor!]); }}>Older parts</button></div>
      {currentError ? <p role="alert" className="pcb-assistant-error">{currentError}</p> : null}
      {!page && !currentError ? <p>Loading catalog parts…</p> : null}
      {page && !page.parts.length ? <p>No parts in this catalog page and state.</p> : null}
      <ul className="pcb-document-list">{page?.parts.map(part => <li key={part.part_id}><button type="button" className="pcb-tool" aria-label={`Inspect catalog part ${part.part_id}`} aria-pressed={selection?.partId === part.part_id} onClick={() => { setSelection({ partId: part.part_id, revisionId: part.head_revision_id }); setNotice(""); }}>Inspect {part.identity.mpn}</button><span>{part.identity.manufacturer} · {part.identity.package}</span><span>{part.state} · version {part.version} · {time(part.updated_at)}</span></li>)}</ul>
    </section>
    {open && selection ? <PartInspector key={selection.partId} boardId={boardId} onPrepared={()=>setRecoveryRefresh(value=>value+1)} selection={selection} onSelect={id => { setSelection(current => current ? id === current.revisionId ? current : {partId:current.partId,revisionId:id,projectId:current.projectId} : current); setNotice(""); }} intent={intents.get(selection.partId) ?? null} saveIntent={intent => saveIntent(selection.partId, intent)} onRecorded={recorded} notice={notice} confirmedPart={confirmedPart} canAuthor={!draft && !intents.has(selection.partId) && !recoveryPending} onAuthor={value => { setDraft(value); setNotice(""); }} /> : null}
  </dialog>;
}

function PartInspector({ boardId, onPrepared, selection, onSelect, intent, saveIntent, onRecorded, notice, confirmedPart, canAuthor, onAuthor }: { boardId:string; onPrepared:()=>void; selection: Selection; onSelect: (id: string) => void; intent: WithdrawalIntent | null; saveIntent: (value: WithdrawalIntent | null) => void; onRecorded: (result: CatalogResponse) => void; notice: string; confirmedPart: CatalogPart | null; canAuthor: boolean; onAuthor: (seed: CatalogReviewSeed) => void }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const partReadEpoch = useRef(0);
  const [readPart, setPart] = useState<CatalogPart | null>(null), [partError, setPartError] = useState("");
  const part = confirmedPart?.part_id === selection.partId && (!readPart || confirmedPart.version > readPart.version) ? confirmedPart : readPart;
  const [refresh, setRefresh] = useState(0), [history, setHistory] = useState(false);
  const [snapshot, setSnapshot] = useState<{ scope: string; data: CatalogSnapshot } | null>(null), [recordError, setRecordError] = useState<{ scope: string; message: string } | null>(null);
  const [actionError, setActionError] = useState("");
  const [recordRefresh, setRecordRefresh] = useState(0);
  const recordScope = JSON.stringify([selection.revisionId, recordRefresh,selection.sha256,selection.projectId]);
  const data = snapshot?.scope === recordScope ? snapshot.data : null;
  const currentRecordError = recordError?.scope === recordScope ? recordError.message : "";
  const current = part?.head_revision_id === selection.revisionId;
  useEffect(() => { if (canAuthor) heading.current?.focus(); }, [canAuthor]);
  useEffect(() => { if (notice) { heading.current?.focus(); heading.current?.scrollIntoView({ block: "start" }); } }, [notice]);
  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        do {
          const epoch = partReadEpoch.current;
          const result = await catalogApi.part(selection.partId, controller.signal);
          if (controller.signal.aborted || epoch !== partReadEpoch.current) return;
          setPart(result); setPartError("");
          await pause(controller.signal);
        } while (!controller.signal.aborted);
      } catch (cause) { if (!controller.signal.aborted) setPartError(message(cause)); }
    })();
    return () => controller.abort();
  }, [selection.partId, refresh]);
  useEffect(() => {
    const controller = new AbortController();
    void catalogApi.snapshot(selection.partId, selection.revisionId, controller.signal).then(result => {
      if (!controller.signal.aborted) {
        if(selection.sha256 && result.metadata.revision.record_sha256 !== selection.sha256 || selection.projectId && result.record.project_id !== selection.projectId) throw new Error("The saved review does not match its cited evidence pin and project.");
        setSnapshot({ scope: recordScope, data: result }); setRecordError(null);
      }
    }).catch(cause => { if (!controller.signal.aborted) setRecordError({ scope: recordScope, message: message(cause) }); });
    return () => controller.abort();
  }, [selection.partId, selection.revisionId,selection.sha256,selection.projectId, recordRefresh, recordScope]);
  function refreshCurrent() { partReadEpoch.current += 1; setRefresh(value => value+1); }
  function confirmed(result: CatalogResponse) { refreshCurrent(); setPart(result.part); setPartError(""); setActionError(""); onRecorded(result); }
  function choose(id: string) { setActionError(""); onSelect(id); }
  return <section className="pcb-analysis-result" aria-labelledby="catalog-part-heading">
    <h3 ref={heading} tabIndex={-1} id="catalog-part-heading">Part inspection</h3>
    {notice ? <p role="status">{notice}</p> : null}
    {actionError ? <p role="alert" className="pcb-assistant-error">{actionError}</p> : null}
    {partError ? <p role="alert" className="pcb-assistant-error">Current catalog state could not be confirmed. {partError}</p> : null}
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" onClick={refreshCurrent}>Refresh part state</button><button type="button" className="pcb-tool" onClick={() => setHistory(value => !value)} aria-expanded={history}>{history ? "Hide review history" : "Show review history"}</button></div>
    {!part ? <p>Loading current part…</p> : <>
      <h4>{part.identity.mpn}</h4><p>{part.identity.manufacturer} · {part.identity.package}</p><p>Current catalog state: <strong>{part.state}</strong> · version {part.version}</p>
      {!current ? <p className="pcb-assistant-notice">Historical review selected. Its claims are not the current catalog snapshot. <button type="button" className="pcb-tool" onClick={() => choose(part.head_revision_id)}>Inspect current record</button></p> : null}
      <Withdrawal key={selection.revisionId} boardId={boardId} onPrepared={onPrepared} part={part} revisionId={selection.revisionId} enabled={Boolean(current && !partError && data && part.state === "reviewed" && canAuthor)} intent={intent} saveIntent={saveIntent} onRecorded={confirmed} onConflict={cause => { setActionError(cause); refreshCurrent(); }} />
    </>}
    {history ? <RevisionHistory partId={selection.partId} selected={selection.revisionId} onSelect={choose} /> : null}
    {currentRecordError ? <p role="alert" className="pcb-assistant-error">{currentRecordError}</p> : null}
    <button type="button" className="pcb-tool" onClick={() => { choose(selection.revisionId); setRecordRefresh(value => value+1); }}>Reload review snapshot</button>
    {!data && !currentRecordError ? <p>Checking the pinned review snapshot…</p> : null}
    {data?.record.review && part && !partError && (current || part.state === "withdrawn") ? <button type="button" className="pcb-tool" disabled={!canAuthor} onClick={() => onAuthor(copyCatalogReview(data,part.head_revision_id))}>{part.state === "withdrawn" ? "Copy review into restoration draft" : "Amend current review"}</button> : null}
    {data ? <CatalogRecordView key={recordScope} snapshot={data} onPrevious={choose} focusOnLoad={!notice && canAuthor} /> : null}
  </section>;
}

function RevisionHistory({ partId, selected, onSelect }: { partId: string; selected: string; onSelect: (id: string) => void }) {
  const [cursors, setCursors] = useState<string[]>([]), [refresh, setRefresh] = useState(0);
  const [snapshot, setSnapshot] = useState<{ before: string | undefined; data: CatalogHistory } | null>(null), [error, setError] = useState("");
  const before = cursors.at(-1), data = snapshot && snapshot.before === before ? snapshot.data : null;
  useEffect(() => {
    const controller = new AbortController();
    void catalogApi.history(partId, before, controller.signal).then(result => { if (!controller.signal.aborted) { setSnapshot({ before, data: result }); setError(""); } }).catch(cause => { if (!controller.signal.aborted) setError(message(cause)); });
    return () => controller.abort();
  }, [partId, before, refresh]);
  return <section aria-labelledby="catalog-review-history-heading"><h4 id="catalog-review-history-heading">Review history</h4>
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" onClick={() => setRefresh(value => value+1)}>Refresh review history</button><button type="button" className="pcb-tool" disabled={!cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Newer reviews</button><button type="button" className="pcb-tool" disabled={!data?.next_cursor} onClick={() => { if (data?.next_cursor) setCursors(current => [...current, data.next_cursor!]); }}>Older reviews</button></div>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    {!data && !error ? <p>Loading review history…</p> : null}
    <ul className="pcb-document-list">{data?.revisions.map(row => <li key={row.revision_id}><button type="button" className="pcb-tool" aria-label={`Inspect review ${row.revision_id}`} aria-pressed={selected === row.revision_id} onClick={() => onSelect(row.revision_id)}>Inspect version {row.version}</button><span>{row.state} · {time(row.created_at)}</span></li>)}</ul>
  </section>;
}

function Withdrawal({ boardId,onPrepared,part, revisionId, enabled, intent, saveIntent, onRecorded, onConflict }: { boardId:string;onPrepared:()=>void;part: CatalogPart; revisionId: string; enabled: boolean; intent: WithdrawalIntent | null; saveIntent: (value: WithdrawalIntent | null) => void; onRecorded: (result: CatalogResponse) => void; onConflict: (message: string) => void }) {
  const [reason, setReason] = useState(() => intent?.reason ?? ""), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const lifetime = useRef<AbortController | null>(null);
  useEffect(() => { const controller = new AbortController(); lifetime.current = controller; return () => { controller.abort(); lifetime.current = null; }; }, []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const signal = lifetime.current?.signal;
    if (!signal || busy || !intent && !enabled) return;
    setError("");
    try {
      const pending = intent ?? { id: crypto.randomUUID(), revision_id: revisionId, reason: withdrawalReason(reason) };
      if (!intent) saveIntent(pending);
      setBusy(true);
      const result = await catalogApi.submit(boardId,{kind:"withdrawal",part_id:part.part_id,body:{client_request_id:pending.id,expected_revision_id:pending.revision_id,reason:pending.reason}},signal,onPrepared);
      if (signal.aborted) return;
      saveIntent(null); onRecorded(result);
    } catch (cause) {
      if (!signal.aborted) {
        if (cause instanceof ClientApiError && [409,410].includes(cause.status)) { saveIntent(null); onConflict(message(cause)); }
        else setError(message(cause));
      }
    } finally { if (!signal.aborted) setBusy(false); }
  }
  if (!enabled && !intent) return null;
  return <form aria-label="Withdraw catalog review" onSubmit={event => void submit(event)} className="pcb-catalog-withdrawal">
    <fieldset disabled={busy}><legend>{intent ? "Resolve saved withdrawal" : "Withdraw current claims"}</legend><p>Withdrawal appends a reason and removes the current claims from catalog use. Earlier reviews remain in history.</p>
      {intent ? <p className="pcb-assistant-notice">A withdrawal submission is unconfirmed. Check the same saved request before making another change.</p> : null}
      <label className="field">Withdrawal reason<textarea value={reason} onChange={event => setReason(event.target.value)} readOnly={Boolean(intent)} required maxLength={8000} rows={3} aria-describedby="catalog-withdrawal-length" /></label>
      <p id="catalog-withdrawal-length" className="pcb-analysis-hint">{[...reason.trim().normalize("NFC")].length.toLocaleString()} / 4,000 characters</p>
      <button type="submit" className="pcb-tool">{busy ? "Checking withdrawal…" : intent ? "Check saved withdrawal" : "Withdraw current review"}</button>
    </fieldset>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
  </form>;
}
