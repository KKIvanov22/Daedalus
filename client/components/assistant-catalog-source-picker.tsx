"use client";
import { useEffect, useRef, useState } from "react";
import { documentApi, type DocumentJob, type DocumentPage } from "@/lib/assistant-document-api";
import { parseApi, type ParseHistory, type PageWindow } from "@/lib/assistant-parse-api";
import type { CatalogCitation, CatalogSourceReference } from "@/lib/assistant-catalog-contracts";
import { quoteMatches } from "@/lib/assistant-catalog-draft";
import { saveCatalogBlob } from "./assistant-catalog-record";
import { formMessage, ReviewText, useFormLifetime } from "./assistant-catalog-form-controls";

export function CatalogSourcePicker({ boardId, projectId, active, sources, onAdd }: { boardId: string; projectId: string; active: boolean; sources: CatalogSourceReference[]; onAdd: (source: CatalogSourceReference) => void }) {
  const [cursors, setCursors] = useState<string[]>([]), [refresh, setRefresh] = useState(0), [selected, setSelected] = useState("");
  const [snapshot, setSnapshot] = useState<{ scope: string; data: DocumentPage } | null>(null), [error, setError] = useState<{ scope: string; message: string } | null>(null);
  const before = cursors.at(-1), scope = JSON.stringify([before]);
  const page = snapshot?.scope === scope ? snapshot.data : null;
  const document = page?.documents.find(item => item.document_id === selected && !sources.some(source => source.document_id === item.document_id));
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void documentApi.list(boardId, before, controller.signal).then(data => { if (!controller.signal.aborted) { setSnapshot({ scope, data }); setError(null); } }).catch(cause => { if (!controller.signal.aborted) setError({ scope, message: formMessage(cause) }); });
    return () => controller.abort();
  }, [boardId, before, scope, refresh, active]);
  return <section aria-label="Choose retained review sources"><h4>Choose retained review sources</h4><p>Retrieve and extract documents in Documents first. Each selected source must belong to this project and have a completed extraction.</p>
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" onClick={() => setRefresh(value => value+1)}>Refresh source documents</button><button type="button" className="pcb-tool" disabled={!cursors.length} onClick={() => setCursors(value => value.slice(0,-1))}>Newer source documents</button><button type="button" className="pcb-tool" disabled={!page?.next_cursor} onClick={() => { if (page?.next_cursor) setCursors(value => [...value,page.next_cursor!]); }}>Older source documents</button></div>
    {error?.scope === scope ? <p role="alert">{error.message}</p> : null}
    <label className="field">Retained document<select value={document ? selected : ""} onChange={event => setSelected(event.target.value)}><option value="">Choose…</option>{page?.documents.filter(item => item.project_id === projectId && item.status === "completed" && item.artifact_available && item.sha256 && !sources.some(source => source.document_id === item.document_id)).map(item => <option value={item.document_id} key={item.document_id}>{item.source_id} · {new Date(item.created_at).toLocaleString()} · {item.document_id}</option>)}</select></label>
    {document ? <ExtractionChoice key={document.document_id} document={document} active={active} onAdd={onAdd} /> : null}
  </section>;
}

function ExtractionChoice({ document, active, onAdd }: { document: DocumentJob; active: boolean; onAdd: (source: CatalogSourceReference) => void }) {
  const [cursors, setCursors] = useState<string[]>([]), [selected, setSelected] = useState(""), [refresh, setRefresh] = useState(0);
  const [snapshot, setSnapshot] = useState<{ scope: string; data: ParseHistory } | null>(null), [error, setError] = useState<{ scope: string; message: string } | null>(null);
  const before = cursors.at(-1), scope = JSON.stringify([before]);
  const page = snapshot?.scope === scope ? snapshot.data : null;
  const job = page?.parses.find(item => item.parse_id === selected);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void parseApi.list(document.document_id, before, controller.signal).then(data => { if (!controller.signal.aborted) { setSnapshot({ scope, data }); setError(null); } }).catch(cause => { if (!controller.signal.aborted) setError({ scope, message: formMessage(cause) }); });
    return () => controller.abort();
  }, [document.document_id, before, scope, refresh, active]);
  return <><div className="pcb-document-controls"><button type="button" className="pcb-tool" onClick={() => setRefresh(value => value+1)}>Refresh source extractions</button><button type="button" className="pcb-tool" disabled={!cursors.length} onClick={() => setCursors(value => value.slice(0,-1))}>Newer source extractions</button><button type="button" className="pcb-tool" disabled={!page?.next_cursor} onClick={() => { if (page?.next_cursor) setCursors(value => [...value,page.next_cursor!]); }}>Older source extractions</button></div>
    {error?.scope === scope ? <p role="alert">{error.message}</p> : null}
    <label className="field">Completed extraction<select value={job ? selected : ""} onChange={event => setSelected(event.target.value)}><option value="">Choose…</option>{page?.parses.filter(item => item.status === "completed" && item.document_id === document.document_id && item.project_id === document.project_id && item.pdf_sha256 === document.sha256).map(item => <option key={item.parse_id} value={item.parse_id}>{new Date(item.created_at).toLocaleString()} · {item.summary.document_pages} pages · {item.parse_id}</option>)}</select></label>
    <button type="button" className="pcb-tool" disabled={!job || job.status !== "completed" || job.pdf_sha256 !== document.sha256} onClick={() => { if (job && document.sha256) onAdd({ document_id: document.document_id, parse_id: job.parse_id, pdf_sha256: document.sha256, document_revision: "", revision_evidence: [] }); }}>Add review source</button>
  </>;
}

export function ReviewSourcePdf({ source, projectId, active }: { source: CatalogSourceReference; projectId: string; active: boolean }) {
  const lifetime = useFormLifetime(active);
  const [error, setError] = useState(""), [busy, setBusy] = useState(false), [notice, setNotice] = useState("");
  async function download() {
    const signal = lifetime.current?.signal; if (!signal || busy) return;
    setBusy(true); setError("");
    try {
      const document = await documentApi.get(source.document_id, signal);
      if (document.project_id !== projectId || document.sha256 !== source.pdf_sha256) throw new Error("The retained source does not match this draft.");
      const blob = await documentApi.download(document, signal); if (signal.aborted) return;
      saveCatalogBlob(blob, `datasheet-${source.document_id}.pdf`); setNotice("Retained PDF downloaded and SHA-256 checked.");
    } catch (cause) { if (!signal.aborted) setError(formMessage(cause)); }
    finally { setBusy(false); }
  }
  return <><button type="button" className="pcb-tool" disabled={busy && active} onClick={() => void download()}>Download review source PDF</button>{error ? <p role="alert">{error}</p> : null}{notice ? <p role="status">{notice}</p> : null}</>;
}

export function CatalogEvidenceBuilder({ sources, projectId, active, onAdd }: { sources: CatalogSourceReference[]; projectId: string; active: boolean; onAdd: (citation: CatalogCitation) => void }) {
  const lifetime = useFormLifetime(active), running = useRef<AbortController | null>(null), pre = useRef<HTMLPreElement>(null);
  const latestAdd = useRef(onAdd);
  useEffect(() => { latestAdd.current = onAdd; }, [onAdd]);
  const [documentId, setDocumentId] = useState(""), [method, setMethod] = useState("parsed_text"), [page, setPage] = useState("1"), [offset, setOffset] = useState("0"), [section, setSection] = useState(""), [quote, setQuote] = useState("");
  const [occurrence, setOccurrence] = useState<{ scope:string; value:string } | null>(null);
  const [visual, setVisual] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState<{ scope: string; message: string } | null>(null);
  const [snapshot, setSnapshot] = useState<{ scope: string; window: PageWindow } | null>(null);
  const source = sources.find(item => item.document_id === documentId), scope = JSON.stringify([documentId, source?.parse_id, page, offset, method]);
  const match = occurrence?.scope === scope ? occurrence.value : "";
  const window = snapshot?.scope === scope ? snapshot.window : null;
  const matches = window ? quoteMatches(window, quote) : [], chosen = matches.length === 1 ? matches[0] : match !== "" && matches.includes(Number(match)) ? Number(match) : null;
  useEffect(() => () => { running.current?.abort(); }, [scope, active]);
  useEffect(() => { if (window) pre.current?.focus(); }, [window]);
  async function inspect(addVisual = false) {
    const parent = lifetime.current?.signal; if (!parent || !source) return;
    running.current?.abort(); const controller = new AbortController(); running.current = controller;
    const signal = AbortSignal.any([parent, controller.signal]); setBusy(true); setError(null);
    try {
      if (!/^[1-9][0-9]*$/.test(page) || Number(page) > 10000 || !/^(0|[1-9][0-9]*)$/.test(offset) || Number(offset) > 200000) throw new Error("Choose a valid page and character-window start.");
      const job = await parseApi.get(source.parse_id, signal);
      signal.throwIfAborted();
      if (job.project_id !== projectId || job.document_id !== source.document_id || job.pdf_sha256 !== source.pdf_sha256 || job.status !== "completed" || Number(page) > (job.summary.document_pages ?? 0)) throw new Error("This page does not match the selected completed extraction.");
      if (addVisual) {
        if (!visual || !section.trim()) throw new Error("Name the section and confirm visual inspection of this retained PDF page.");
        latestAdd.current({ document_id: source.document_id, location: { method: "pdf_visual_review", page: Number(page), section: section.trim().normalize("NFC") } });
      } else {
        const result = await parseApi.text(job, Number(page), Number(offset), signal);
        if (!signal.aborted) setSnapshot({ scope, window: result });
      }
    } catch (cause) { if (!signal.aborted) setError({ scope, message: formMessage(cause) }); }
    finally { if (running.current === controller) setBusy(false); }
  }
  return <section aria-label="Capture source evidence"><h4>Capture source evidence</h4><p>Evidence is a source location. Choose separately which revision, identity or claim it supports.</p>
    <label className="field">Evidence source<select value={source ? documentId : ""} onChange={event => { setDocumentId(event.target.value); setVisual(false); }}><option value="">Choose…</option>{sources.map(item => <option value={item.document_id} key={item.document_id}>{item.document_revision || "Revision not entered"} · {item.document_id}</option>)}</select></label>
    <label className="field">Evidence method<select value={method} onChange={event => { setMethod(event.target.value); setVisual(false); }}><option value="parsed_text">Parsed text</option><option value="pdf_visual_review">Visual PDF review</option></select></label>
    <ReviewText label="Evidence page" value={page} literal onChange={value => { setPage(value); setVisual(false); }} max={5} />
    <ReviewText label="Evidence section" value={section} onChange={setSection} />
    {method === "parsed_text" ? <><ReviewText label="Page window start character" value={offset} literal onChange={setOffset} max={6} /><button type="button" className="pcb-tool" disabled={!source || busy && active} onClick={() => void inspect()}>Load evidence page window</button>
      {window ? <><p>Page hash checked. Characters {window.offset}–{window.next_offset ?? window.text_chars} of {window.text_chars}. Extraction can lose table layout; inspect the PDF before interpreting it.</p><pre ref={pre} tabIndex={0} onKeyDown={event => event.stopPropagation()} className="pcb-catalog-source-window" aria-label="Evidence page text">{window.text}</pre>{window.next_offset !== null ? <button type="button" className="pcb-tool" onClick={() => setOffset(String(window.next_offset))}>Next evidence text window</button> : null}
        <ReviewText label="Exact evidence quote" value={quote} multiline literal max={2000} onChange={value => { setQuote(value); setOccurrence(null); }} />
        {matches.length > 1 ? <label className="field">Quote occurrence<select value={match} onChange={event => setOccurrence({ scope,value:event.target.value })}><option value="">Choose the intended occurrence…</option>{matches.map(value => <option value={String(value)} key={value}>Page character {value}</option>)}</select></label> : <p>{matches.length === 1 ? `Exact quote found at page character ${matches[0]}.` : "Enter an exact nonempty quote from this window (up to 2,000 characters)."}</p>}
        {matches.length === 100 ? <p>Showing the first 100 matches. Use a more distinct quote or advance the window.</p> : null}
        <button type="button" className="pcb-tool" disabled={chosen === null || !section.trim()} onClick={() => { if (chosen !== null) onAdd({ document_id: documentId, location: { method: "parsed_text", page: window.page, section: section.trim().normalize("NFC"), text_sha256: window.text_sha256, offset: chosen, quote } }); }}>Add exact text evidence</button>
      </> : null}</> : <><label className="field"><span><input type="checkbox" checked={visual} onChange={event => setVisual(event.target.checked)} /> I inspected this page in the retained PDF.</span></label><button type="button" className="pcb-tool" disabled={!source || !visual || !section.trim() || busy && active} onClick={() => void inspect(true)}>Add visual page evidence</button></>}
    {error?.scope === scope ? <p role="alert">{error.message}</p> : null}
  </section>;
}
