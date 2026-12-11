"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { parseActive, parseApi, type PageWindow, type ParsedPage, type ParseEvent, type ParseHistory, type ParseIntent, type ParseIntents, type ParseJob } from "@/lib/assistant-parse-api";
import { pageSelection } from "@/lib/assistant-page-selection";

const message = (cause: unknown) => cause instanceof Error ? cause.message : "Unable to inspect page extraction.";
const time = (value: string) => new Date(value).toLocaleString();
const pause = (signal: AbortSignal) => new Promise<void>(resolve => {
  const finish = () => { clearTimeout(timer); signal.removeEventListener("abort", finish); resolve(); };
  const timer = setTimeout(finish, 4000); signal.addEventListener("abort", finish, { once: true });
  if (signal.aborted) finish();
});

export function AssistantDocumentParses({ documentId, available, intents, saveIntent }: { documentId: string; available: boolean; intents: ParseIntents; saveIntent: (documentId: string, intent: ParseIntent | null) => void }) {
  const [mode, setMode] = useState<"all" | "selected">(() => intents.get(documentId)?.mode ?? "all");
  const [text, setText] = useState(() => intents.get(documentId)?.text ?? "");
  const [cursors, setCursors] = useState<string[]>([]);
  const [refresh, setRefresh] = useState(0);
  const [snapshot, setSnapshot] = useState<{ before: string | undefined; history: ParseHistory } | null>(null);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const lifetime = useRef<AbortController | null>(null);
  const before = cursors.at(-1);
  const history = snapshot && snapshot.before === before ? snapshot.history : null;
  useEffect(() => { const scope = new AbortController(); lifetime.current = scope; return () => { scope.abort(); lifetime.current = null; }; }, []);
  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        do {
          const result = await parseApi.list(documentId, before, controller.signal);
          if (controller.signal.aborted) return;
          setSnapshot({ before, history: result }); setError("");
          setSelected(current => current || result.parses[0]?.parse_id || "");
          if (!result.parses.some(parseActive)) return;
          await pause(controller.signal);
        } while (!controller.signal.aborted);
      } catch (cause) { if (!controller.signal.aborted) setError(message(cause)); }
    })();
    return () => controller.abort();
  }, [documentId, before, refresh]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const signal = lifetime.current?.signal;
    if (!history || !signal || submitting) return;
    setError("");
    try {
      const pages = mode === "all" ? null : pageSelection(text, history.limits);
      const key = JSON.stringify(pages);
      let intent = intents.get(documentId);
      if (intent && intent.key !== key) throw new Error("Retry or explicitly forget the saved extraction before changing its page selection.");
      if (!intent) { intent = { key, id: crypto.randomUUID(), mode, text, pages }; saveIntent(documentId, intent); }
      setSubmitting(true);
      const job = await parseApi.create(documentId, pages, intent.id, signal);
      if (signal.aborted) return;
      saveIntent(documentId, null); setSelected(job.parse_id); setCursors([]); setRefresh(value => value+1);
    } catch (cause) { if (!signal.aborted) setError(message(cause)); }
    finally { if (!signal.aborted) setSubmitting(false); }
  }

  function forgetIntent() {
    if (!window.confirm("Forget this extraction request identity? If the server accepted it, the extraction may continue. Recover it before starting a different extraction.")) return;
    try { saveIntent(documentId, null); setError(""); }
    catch (cause) { setError(message(cause)); }
  }

  return <section aria-labelledby="document-extractions-heading">
    <h4 id="document-extractions-heading">Page extraction</h4>
    <p>Extract source text for inspection. Page order and tables require review against the retained PDF. Extracted text does not verify part identity or ratings.</p>
    {intents.has(documentId) && !submitting ? <div className="pcb-assistant-notice"><p>An earlier extraction request is unconfirmed. Retry its exact page selection to recover the same server job.</p><button type="button" className="pcb-tool" onClick={forgetIntent}>Forget unresolved extraction identity</button></div> : null}
    <form aria-label="Extract document pages" onSubmit={event => void submit(event)}>
      <fieldset disabled={submitting || !available || !history}>
        <legend>Extraction scope</legend>
        <label className="field">Pages to extract<select value={mode} disabled={intents.has(documentId)} onChange={event => setMode(event.target.value as "all" | "selected")}><option value="all">All pages</option><option value="selected">Selected pages</option></select></label>
        {mode === "selected" ? <label className="field">Page numbers or ranges<input value={text} disabled={intents.has(documentId)} onChange={event => setText(event.target.value)} maxLength={4096} required placeholder="1, 3-5" autoComplete="off" /></label> : null}
        {history ? <p className="pcb-analysis-hint">Each request allows up to {history.limits.selected_pages} selected pages. Use a selection for longer PDFs.</p> : null}
        <button type="submit" className="pcb-tool">{submitting ? "Submitting extraction…" : intents.has(documentId) ? "Retry saved extraction" : "Extract pages"}</button>
      </fieldset>
    </form>
    {!available ? <p>A retained PDF is required for a new extraction. Earlier extraction records remain inspectable.</p> : null}
    {error ? <p className="pcb-assistant-error" role="alert">{error}</p> : null}
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" onClick={() => setRefresh(value => value+1)}>Refresh extractions</button>
      <button type="button" className="pcb-tool" disabled={!cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Newer extractions</button>
      <button type="button" className="pcb-tool" disabled={!history?.next_cursor} onClick={() => { if (history?.next_cursor) setCursors(current => [...current, history.next_cursor!]); }}>Older extractions</button></div>
    {!history && !error ? <p>Loading extractions…</p> : null}
    {history?.parses.length === 0 ? <p>No page extractions on this page.</p> : null}
    <ul className="pcb-document-list">{history?.parses.map(job => <li key={job.parse_id}><button type="button" className="pcb-tool" aria-label={`Inspect extraction ${job.parse_id}`} aria-pressed={selected === job.parse_id} onClick={() => setSelected(job.parse_id)}>Inspect extraction</button><span>{job.status} · {time(job.created_at)} · {job.selection.pages ? `${job.selection.pages.length} selected pages` : "All pages requested"}</span></li>)}</ul>
    {selected ? <ExtractionResult key={selected} id={selected} onChanged={() => setRefresh(value => value+1)} /> : null}
  </section>;
}

function ExtractionResult({ id, onChanged }: { id: string; onChanged: () => void }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [job, setJob] = useState<ParseJob | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [audit, setAudit] = useState<{ events: ParseEvent[]; complete: boolean } | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);
  const lifetime = useRef<AbortController | null>(null);
  useEffect(() => { const scope = new AbortController(); lifetime.current = scope; heading.current?.focus(); return () => { scope.abort(); lifetime.current = null; }; }, []);
  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        do {
          const result = await parseApi.get(id, controller.signal);
          if (controller.signal.aborted) return;
          setJob(result); setError("");
          if (!parseActive(result)) return;
          await pause(controller.signal);
        } while (!controller.signal.aborted);
      } catch (cause) { if (!controller.signal.aborted) setError(message(cause)); }
    })();
    return () => controller.abort();
  }, [id, refresh]);
  async function cancel() {
    const signal = lifetime.current?.signal;
    if (!signal || busy) return;
    setBusy(true); setActionError("");
    try {
      const updated = await parseApi.cancel(id, signal);
      if (signal.aborted) return;
      heading.current?.focus(); setJob(updated); setAudit(null); setRefresh(value => value+1); onChanged();
      setNotice(updated.status === "cancelled" ? "Extraction cancelled." : parseActive(updated) && updated.cancel_requested ? "Extraction cancellation requested." : `Extraction already ${updated.status}.`);
    } catch (cause) { if (!signal.aborted) setActionError(message(cause)); }
    finally { if (!signal.aborted) setBusy(false); }
  }
  async function loadAudit() {
    const signal = lifetime.current?.signal;
    if (!signal || auditLoading) return;
    setAuditLoading(true); setActionError("");
    try {
      const result = await parseApi.events(id, audit?.events.at(-1)?.sequence ?? 0, signal);
      if (!signal.aborted) setAudit(current => ({ events: [...(current?.events ?? []), ...result.events], complete: result.complete }));
    } catch (cause) { if (!signal.aborted) setActionError(message(cause)); }
    finally { if (!signal.aborted) setAuditLoading(false); }
  }
  return <section className="pcb-analysis-result" aria-labelledby="extraction-inspection-heading">
    <h5 ref={heading} id="extraction-inspection-heading" tabIndex={-1}>Extraction inspection</h5>
    {error || actionError ? <p role="alert" className="pcb-assistant-error">{error || actionError}</p> : null}
    {notice ? <p role="status">{notice}</p> : null}
    <button className="pcb-tool" type="button" onClick={() => { setAudit(null); setRefresh(value => value+1); }}>Refresh extraction</button>
    {!job ? <p>Loading extraction…</p> : <>
      <dl className="pcb-document-facts"><dt>Status</dt><dd>{job.status}{parseActive(job) && job.cancel_requested ? " · cancellation requested" : ""}</dd><dt>Extraction ID</dt><dd>{job.parse_id}</dd><dt>PDF SHA-256</dt><dd>{job.pdf_sha256}</dd><dt>Parser SHA-256</dt><dd>{job.parser_sha256}</dd><dt>Created</dt><dd>{time(job.created_at)}</dd></dl>
      {job.error_code ? <p className="pcb-assistant-notice">Extraction ended: {job.error_code.replaceAll("_", " ")}. A new extraction uses a new request.</p> : null}
      {parseActive(job) ? <button type="button" className="pcb-tool" disabled={busy || job.cancel_requested} onClick={() => void cancel()}>Cancel extraction</button> : null}
      {job.status === "completed" ? <><p className="pcb-assistant-notice">Unverified source text. OCR and layout reconstruction were not performed.</p><p>{job.summary.selected_pages?.length} selected of {job.summary.document_pages} document pages · {job.summary.status === "text_unavailable" ? "No extractable text in the selected pages" : "Source text extracted"}</p><ExtractedPages job={job} /></> : null}
      <button className="pcb-tool" type="button" disabled={auditLoading || Boolean(audit?.complete && (audit.events.at(-1)?.sequence ?? 0) >= job.event_sequence)} onClick={() => void loadAudit()}>{auditLoading ? "Loading extraction audit…" : audit ? "More extraction audit events" : "Load extraction audit"}</button>
      {audit ? <ol>{audit.events.map(event => <li key={event.sequence}>#{event.sequence} · {event.type.replaceAll("_", " ")} · {time(event.created_at)}</li>)}</ol> : null}
    </>}
  </section>;
}

function ExtractedPages({ job }: { job: ParseJob }) {
  const [cursors, setCursors] = useState<number[]>([]);
  const [snapshot, setSnapshot] = useState<{ after: number; pages: ParsedPage[]; next_after: number | null } | null>(null);
  const [selected, setSelected] = useState(0);
  const [error, setError] = useState("");
  const after = cursors.at(-1) ?? 0;
  const page = snapshot?.after === after ? snapshot : null;
  useEffect(() => {
    const controller = new AbortController();
    void parseApi.pages(job.parse_id, after, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setSnapshot({ after, ...result }); setSelected(current => current || result.pages[0]?.page || 0); setError("");
    }).catch(cause => { if (!controller.signal.aborted) setError(message(cause)); });
    return () => controller.abort();
  }, [job.parse_id, after]);
  return <section aria-label="Extracted page index">
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={!cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Earlier pages</button><button type="button" className="pcb-tool" disabled={page?.next_after == null} onClick={() => { if (page?.next_after != null) setCursors(current => [...current, page.next_after!]); }}>Later pages</button></div>
    {!page && !error ? <p>Loading page index…</p> : null}
    <ul className="pcb-document-list">{page?.pages.map(row => <li key={row.page}><button className="pcb-tool" type="button" aria-pressed={row.page === selected} onClick={() => setSelected(row.page)}>Read page {row.page}</button><span>{row.text_chars.toLocaleString()} characters · {row.status === "no_text" ? "No extractable text" : "Unverified source text"}{row.removed_controls ? ` · ${row.removed_controls} control characters removed` : ""}</span></li>)}</ul>
    {selected ? <PageReader key={selected} job={job} page={selected} /> : null}
  </section>;
}

function PageReader({ job, page }: { job: ParseJob; page: number }) {
  const [offsets, setOffsets] = useState<number[]>([]);
  const [snapshot, setSnapshot] = useState<PageWindow | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const offset = offsets.at(-1) ?? 0;
  const window = snapshot?.offset === offset ? snapshot : null;
  useEffect(() => { heading.current?.focus(); }, []);
  useEffect(() => {
    const controller = new AbortController();
    void parseApi.text(job, page, offset, controller.signal).then(result => { if (!controller.signal.aborted) { setSnapshot(result); setError(""); } }).catch(cause => { if (!controller.signal.aborted) setError(message(cause)); });
    return () => controller.abort();
  }, [job, page, offset, refresh]);
  return <section aria-labelledby="source-page-heading">
    <h6 id="source-page-heading" tabIndex={-1} ref={heading}>Source page {page}</h6>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" onClick={() => setRefresh(value => value+1)}>Refresh page text</button><button type="button" className="pcb-tool" disabled={!offsets.length} onClick={() => setOffsets(current => current.slice(0, -1))}>Previous text window</button><button type="button" className="pcb-tool" disabled={window?.next_offset == null} onClick={() => { if (window?.next_offset != null) setOffsets(current => [...current, window.next_offset!]); }}>Next text window</button></div>
    {!window && !error ? <p>Loading source text…</p> : null}
    {window ? <><p>Characters {window.offset}–{window.next_offset ?? window.text_chars} of {window.text_chars}. Text hash: {window.text_sha256}</p><pre aria-label={`Extracted text for page ${page}`}>{window.text || "No extractable text on this page. Inspect the retained PDF."}</pre></> : null}
  </section>;
}
