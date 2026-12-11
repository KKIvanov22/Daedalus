"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { documentActive, documentApi, type DocumentEvent, type DocumentJob, type DocumentPage, type DocumentReceipt, type DocumentRegistry } from "@/lib/assistant-document-api";
import type { ParseIntent, ParseIntents } from "@/lib/assistant-parse-api";
import { clearAssistantRecovery, readAssistantRecovery, removeAssistantRecovery, saveAssistantRecovery, type AssistantRecoveryRecord } from "@/lib/assistant-command-recovery";
import dynamic from "next/dynamic";

const DocumentParses = dynamic(() => import("./assistant-document-parses").then(module => module.AssistantDocumentParses), { ssr: false });

const message = (cause: unknown) => cause instanceof Error ? cause.message : "Unable to read the document library.";
const time = (value: string) => new Date(value).toLocaleString();
const wait = (signal: AbortSignal) => new Promise<void>(resolve => {
  const finish = () => { clearTimeout(timer); signal.removeEventListener("abort", finish); resolve(); };
  const timer = setTimeout(finish, 4000);
  signal.addEventListener("abort", finish, { once: true });
  if (signal.aborted) finish();
});

export function AssistantDocumentLibrary({ boardId, ownerId, open, onClose }: { boardId: string; ownerId: string; open: boolean; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [parseIntents, setParseIntents] = useState<ParseIntents>(() => new Map());
  const [recoveryReady, setRecoveryReady] = useState(false);
  const [recoveryError, setRecoveryError] = useState("");
  const [pendingDocument, setPendingDocument] = useState<AssistantRecoveryRecord | null>(null);
  function saveParseIntent(documentId: string, intent: ParseIntent | null) {
    if (intent) {
      try { saveAssistantRecovery(window.sessionStorage, ownerId, boardId, { kind: "parse", key: documentId, request_id: intent.id, revision: null, input: { pages: intent.pages, mode: intent.mode, text: intent.text } }); }
      catch (cause) { setRecoveryError(message(cause)); throw cause; }
    } else {
      try { removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "parse", documentId); }
      catch (cause) { setRecoveryError(message(cause)); throw cause; }
    }
    setParseIntents(current => { const updated = new Map(current); if (intent) updated.set(documentId, intent); else updated.delete(documentId); return updated; });
  }
  const [registry, setRegistry] = useState<DocumentRegistry | null>(null);
  const [sourceId, setSourceId] = useState("");
  const [url, setUrl] = useState("");
  const [snapshot, setSnapshot] = useState<{ scope: string; page: DocumentPage } | null>(null);
  const [cursors, setCursors] = useState<string[]>([]);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const [historyError, setHistoryError] = useState<{ scope: string; message: string } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // A failed or interrupted POST retains its identity, including after closing
  // and reopening this dialog. A retry cannot admit a second logical request.
  const lifetime = useRef<AbortController | null>(null);
  const before = cursors.at(-1);
  const scope = before ?? "";
  const page = snapshot?.scope === scope ? snapshot.page : null;
  const listError = historyError?.scope === scope ? historyError.message : "";
  const source = registry?.sources.find(row => row.source_id === sourceId);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      try {
        const records = readAssistantRecovery(window.sessionStorage, ownerId, boardId);
        const documentRecord = records.find(record => record.kind === "document" && record.key === "create") ?? null;
        if (documentRecord) {
          const input = documentRecord.input as { source_id?: unknown; url?: unknown };
          if (typeof input.source_id !== "string" || typeof input.url !== "string" || documentRecord.request_id === null) throw new Error("Saved retrieval recovery is incomplete. Remove it before continuing.");
          setPendingDocument(documentRecord); setSourceId(input.source_id); setUrl(input.url);
        }
        const intents = new Map<string, ParseIntent>();
        for (const record of records.filter(row => row.kind === "parse")) {
          const input = record.input as { pages?: unknown; mode?: unknown; text?: unknown };
          if (record.request_id === null || !(input.pages === null || Array.isArray(input.pages) && input.pages.every(page => Number.isSafeInteger(page) && (page as number) > 0)) || (input.mode !== "all" && input.mode !== "selected") || typeof input.text !== "string") throw new Error("Saved extraction recovery is incomplete. Remove it before continuing.");
          intents.set(record.key, { key: JSON.stringify(input.pages), id: record.request_id, mode: input.mode, text: input.text, pages: input.pages as number[] | null });
        }
        setParseIntents(intents);
      } catch (cause) { setRecoveryError(message(cause)); }
      finally { setRecoveryReady(true); }
    }, 0);
    return () => window.clearTimeout(timer);
  }, [ownerId, boardId]);

  useEffect(() => {
    if (!open) { dialog.current?.close(); return; }
    const controller = new AbortController(); lifetime.current = controller;
    if (!dialog.current?.open) dialog.current?.showModal();
    return () => { controller.abort(); lifetime.current = null; };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void documentApi.sources(boardId, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setReadError(""); setRegistry(result); setSourceId(current => result.sources.some(row => row.source_id === current) ? current : result.sources[0]?.source_id ?? "");
    }).catch(cause => { if (!controller.signal.aborted) setReadError(message(cause)); });
    return () => controller.abort();
  }, [boardId, open, refresh]);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    void (async () => {
      try {
        do {
          const result = await documentApi.list(boardId, before, controller.signal);
          if (controller.signal.aborted) return;
          setHistoryError(null); setSnapshot({ scope, page: result });
          if (!result.documents.some(documentActive)) return;
          await wait(controller.signal);
        } while (!controller.signal.aborted);
      } catch (cause) { if (!controller.signal.aborted) setHistoryError({ scope, message: message(cause) }); }
    })();
    return () => controller.abort();
  }, [boardId, before, scope, refresh, open]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const signal = lifetime.current?.signal;
    if (submitting || !source || !signal || !recoveryReady || recoveryError) return;
    const target = url.trim(), input = { source_id: sourceId, url: target };
    if (pendingDocument && JSON.stringify(pendingDocument.input) !== JSON.stringify(input)) { setError("Retry or explicitly forget the saved retrieval before editing its request."); return; }
    const requestId = pendingDocument?.request_id ?? crypto.randomUUID();
    setSubmitting(true); setError("");
    try {
      const saved = saveAssistantRecovery(window.sessionStorage, ownerId, boardId, { kind: "document", key: "create", request_id: requestId, revision: null, input });
      setPendingDocument(saved.find(record => record.kind === "document" && record.key === "create") ?? null);
      const job = await documentApi.create(boardId, sourceId, target, requestId, signal);
      if (signal.aborted) return;
      removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "document", "create"); setPendingDocument(null); setUrl(""); setSelected(job.document_id); setCursors([]); setRefresh(value => value + 1);
    } catch (cause) { if (!signal.aborted) setError(message(cause)); }
    finally { if (!signal.aborted) setSubmitting(false); }
  }

  return <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-analysis-dialog pcb-document-library" aria-labelledby="document-library-heading" onCancel={event => { if (submitting) event.preventDefault(); }} onClose={onClose}>
    <button type="button" className="pcb-tool" disabled={submitting} onClick={() => dialog.current?.close()} autoFocus>Close document library</button>
    <h2 id="document-library-heading">Project document library</h2>
    <p>Documents are shared across this project’s boards. Retrieval preserves the source and exact PDF bytes. It does not verify part identity, electrical ratings or applicability to a board revision.</p>
    <form onSubmit={event => void submit(event)} aria-label="Retrieve a source document">
      <fieldset disabled={submitting || !recoveryReady || Boolean(recoveryError) || !registry?.ready}>
        <legend>Retrieve a PDF</legend>
        <label className="field">Approved source<select value={sourceId} onChange={event => setSourceId(event.target.value)} required disabled={Boolean(pendingDocument)}>{registry?.sources.map(row => <option key={row.source_id} value={row.source_id}>{row.label}</option>)}</select></label>
        {source ? <p className="pcb-analysis-hint">Allowed locations: {source.origins.map(origin => `${origin.host}: ${origin.path_prefixes.join(", ")}`).join("; ")}. {registry ? `Maximum ${(registry.max_document_bytes / 1048576).toLocaleString()} MiB.` : ""}</p> : null}
        <label className="field">PDF source URL<input type="url" value={url} onChange={event => setUrl(event.target.value)} required maxLength={2048} autoComplete="off" placeholder="https://" disabled={Boolean(pendingDocument)} /></label>
        {pendingDocument ? <p role="status">Retry this exact saved request to recover its server result. The request keeps the original source and URL.</p> : null}
        <button type="submit" className="pcb-tool" disabled={!source || !url.trim() || Boolean(recoveryError)}>{submitting ? "Submitting retrieval…" : pendingDocument ? "Retry saved retrieval" : "Retrieve PDF"}</button>
      </fieldset>
    </form>
    {pendingDocument ? <button type="button" className="pcb-tool" disabled={submitting} onClick={() => { if (!window.confirm("Forget this local request identity? If the server accepted the retrieval, it may continue. Inspect retrieval history before starting another.")) return; try { removeAssistantRecovery(window.sessionStorage, ownerId, boardId, "document", "create"); setPendingDocument(null); setError(""); } catch (cause) { setRecoveryError(message(cause)); } }}>Forget unresolved retrieval identity</button> : null}
    {recoveryError ? <div role="alert"><p className="pcb-assistant-error">{recoveryError}</p><button type="button" className="pcb-tool" onClick={() => { try { clearAssistantRecovery(window.sessionStorage, ownerId, boardId); setPendingDocument(null); setParseIntents(new Map()); setRecoveryError(""); } catch (cause) { setRecoveryError(message(cause)); } }}>Remove invalid assistant recovery</button></div> : null}
    {registry && !registry.ready ? <p className="pcb-assistant-notice">No approved document sources are configured. An administrator must approve a publisher before retrieval is available.</p> : null}
    {error ? <p role="alert" className="pcb-assistant-error">{error} Retry unchanged input to check the same saved request.</p> : null}
    {readError ? <p role="alert" className="pcb-assistant-error">{readError}</p> : null}
    {listError ? <p role="alert" className="pcb-assistant-error">{listError}</p> : null}
    <section aria-labelledby="document-history-heading">
      <h3 id="document-history-heading">Retrieval history</h3>
      <div className="pcb-document-controls"><button type="button" className="pcb-tool" onClick={() => setRefresh(value => value + 1)}>Refresh documents</button>
        <button type="button" className="pcb-tool" disabled={!cursors.length} onClick={() => setCursors(current => current.slice(0, -1))}>Newer documents</button>
        <button type="button" className="pcb-tool" disabled={!page?.next_cursor} onClick={() => { if (page?.next_cursor) setCursors(current => [...current, page.next_cursor!]); }}>Older documents</button></div>
      {!page && !listError ? <p role="status">Loading documents…</p> : null}
      {page?.documents.length === 0 ? <p>No retrievals on this page.</p> : null}
      <ul className="pcb-document-list">{page?.documents.map(job => <li key={job.document_id}>
        <button type="button" className="pcb-tool" aria-label={`Inspect document ${job.document_id}`} aria-pressed={selected === job.document_id} onClick={() => setSelected(job.document_id)}>Inspect document</button>
        <span>{job.source_id} · {job.status}{documentActive(job) && job.cancel_requested ? " · cancellation requested" : ""} · {time(job.created_at)}</span><span>{job.url}</span>
      </li>)}</ul>
    </section>
    {open && selected && recoveryReady ? <DocumentDetail key={selected} id={selected} parseIntents={parseIntents} saveParseIntent={saveParseIntent} onChanged={() => setRefresh(value => value + 1)} /> : null}
  </dialog>;
}

function DocumentDetail({ id, parseIntents, saveParseIntent, onChanged }: { id: string; parseIntents: ParseIntents; saveParseIntent: (documentId: string, intent: ParseIntent | null) => void; onChanged: () => void }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [job, setJob] = useState<DocumentJob | null>(null);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [audit, setAudit] = useState<{ events: DocumentEvent[]; complete: boolean } | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  useEffect(() => { const scope = new AbortController(); controller.current = scope; return () => { scope.abort(); controller.current = null; }; }, []);
  useEffect(() => {
    const scope = new AbortController();
    void (async () => {
      try {
        do {
          const result = await documentApi.get(id, scope.signal);
          if (scope.signal.aborted) return;
          setReadError(""); setJob(result);
          if (!documentActive(result) && !(result.status === "completed" && !["uploaded", "failed"].includes(result.storage_status))) return;
          await wait(scope.signal);
        } while (!scope.signal.aborted);
      } catch (cause) { if (!scope.signal.aborted) setReadError(message(cause)); }
    })();
    return () => scope.abort();
  }, [id, refresh]);

  async function action(kind: "cancel" | "download") {
    const signal = controller.current?.signal;
    if (!job || busy || !signal) return;
    setBusy(true); setError(""); setNotice("");
    try {
      if (kind === "cancel") {
        const updated = await documentApi.cancel(id, signal);
        if (signal.aborted) return;
        heading.current?.focus();
        setJob(updated); setNotice(updated.status === "cancelled" ? "Retrieval cancelled." : documentActive(updated) && updated.cancel_requested ? "Cancellation requested." : `Retrieval already ${updated.status}.`); setAudit(null); setRefresh(value => value + 1); onChanged();
      } else {
        const blob = await documentApi.download(job, signal);
        if (signal.aborted) return;
        const url = URL.createObjectURL(blob), link = document.createElement("a");
        link.href = url; link.download = `datasheet-${id}.pdf`; document.body.append(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000); setNotice("PDF downloaded. Its SHA-256 matches the saved receipt.");
      }
    } catch (cause) { if (!signal.aborted) { setError(message(cause)); setRefresh(value => value + 1); } }
    finally { if (!signal.aborted) setBusy(false); }
  }
  async function loadAudit() {
    const signal = controller.current?.signal;
    if (!signal || auditLoading) return;
    setAuditLoading(true); setError("");
    try {
      const after = audit?.events.at(-1)?.sequence ?? 0;
      const result = await documentApi.events(id, after, signal);
      if (!signal.aborted) setAudit(current => ({ events: [...(current?.events ?? []), ...result.events], complete: result.complete }));
    } catch (cause) { if (!signal.aborted) setError(message(cause)); }
    finally { if (!signal.aborted) setAuditLoading(false); }
  }
  const receipt = job?.receipt.schema === "datasheet_fetch/1" ? job.receipt as DocumentReceipt : null;
  return <section className="pcb-analysis-result" aria-labelledby="document-detail-heading">
    <h3 ref={heading} tabIndex={-1} id="document-detail-heading">Document inspection</h3>
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    {readError ? <p role="alert" className="pcb-assistant-error">{readError}</p> : null}
    {notice ? <p role="status">{notice}</p> : null}
    <button type="button" className="pcb-tool" onClick={() => { setError(""); setAudit(null); setRefresh(value => value + 1); }}>Refresh document</button>
    {!job ? <p>{readError ? "Document details are unavailable." : "Loading document…"}</p> : <>
      <dl className="pcb-document-facts">
        <dt>Document ID</dt><dd>{job.document_id}</dd><dt>Retrieval status</dt><dd>{job.status}{documentActive(job) && job.cancel_requested ? " · cancellation requested" : ""}</dd>
        <dt>Source</dt><dd>{job.source_id}</dd><dt>Requested URL</dt><dd>{job.url}</dd><dt>Created</dt><dd>{time(job.created_at)}</dd>
        <dt>Attempts</dt><dd>{job.attempts}</dd><dt>Storage status</dt><dd>{job.storage_status}{job.storage_error ? ` · ${job.storage_error.replaceAll("_", " ")}` : ""}</dd>
      </dl>
      {job.error_code ? <p className="pcb-assistant-error">Retrieval ended: {job.error_code.replaceAll("_", " ")}. A new retrieval requires a new request.</p> : null}
      {documentActive(job) ? <button type="button" className="pcb-tool" disabled={busy || job.cancel_requested} onClick={() => void action("cancel")}>Cancel retrieval</button> : null}
      {job.status === "completed" ? <><p className="pcb-assistant-notice">Unparsed PDF — specifications are not verified. No component identity or board applicability has been established.</p>
        <button type="button" className="pcb-tool" disabled={busy || !job.artifact_available} onClick={() => void action("download")}>{busy ? "Working…" : "Download retained PDF"}</button>
        {!job.artifact_available ? <p>The retained PDF is unavailable. Its retrieval receipt remains available.</p> : null}</> : null}
      {receipt ? <details open><summary>Retrieval receipt</summary><dl className="pcb-document-facts">
        <dt>Verification</dt><dd>{receipt.status}</dd><dt>Retrieved</dt><dd>{time(receipt.fetched_at)}</dd><dt>Final URL</dt><dd>{receipt.final_url}</dd>
        <dt>Size (bytes)</dt><dd>{receipt.size_bytes.toLocaleString()}</dd><dt>SHA-256</dt><dd>{receipt.sha256}</dd>
        <dt>Source policy SHA-256</dt><dd>{receipt.source_policy_sha256}</dd><dt>Fetcher SHA-256</dt><dd>{receipt.fetcher_sha256}</dd>
        <dt>Content type</dt><dd>{receipt.content_type}</dd><dt>Publisher ETag</dt><dd>{receipt.etag ?? "Not supplied"}</dd><dt>Publisher last modified</dt><dd>{receipt.last_modified ?? "Not supplied"}</dd>
        <dt>Redirects</dt><dd>{receipt.redirects.length ? <ol>{receipt.redirects.map((url, index) => <li key={index}>{url}</li>)}</ol> : "None"}</dd>
      </dl></details> : null}
      <h4>Retrieval audit</h4><button type="button" className="pcb-tool" disabled={auditLoading || audit?.complete} onClick={() => void loadAudit()}>{auditLoading ? "Loading audit…" : audit ? "More audit events" : "Load audit events"}</button>
      {audit ? <ol>{audit.events.map(event => <li key={event.sequence}>#{event.sequence} · {event.type.replaceAll("_", " ")} · {time(event.created_at)}</li>)}</ol> : null}
      {job.status === "completed" ? <DocumentParses documentId={id} available={job.artifact_available} intents={parseIntents} saveIntent={saveParseIntent} /> : null}
    </>}
  </section>;
}
