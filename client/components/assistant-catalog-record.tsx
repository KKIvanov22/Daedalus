"use client";

import { useEffect, useRef, useState } from "react";
import { catalogApi } from "@/lib/assistant-catalog-api";
import type { CatalogAttribute, CatalogCitation, CatalogLocation, CatalogRecord, CatalogSnapshot, CatalogSource } from "@/lib/assistant-catalog-contracts";
import type { PageWindow } from "@/lib/assistant-parse-api";

const label = (value: string) => value.replaceAll("_", " ");
const time = (value: string) => new Date(value).toLocaleString();
const message = (cause: unknown) => cause instanceof Error ? cause.message : "Unable to inspect the source.";
export function saveCatalogBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob), anchor = document.createElement("a");
  anchor.href = url; anchor.download = filename; document.body.append(anchor); anchor.click(); anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function quantity(value: string, unit: string) { return `${value}${unit === "1" ? "" : ` ${unit}`}`; }

export function CatalogRecordView({ snapshot, onPrevious, focusOnLoad }: { snapshot: CatalogSnapshot; onPrevious: (id: string) => void; focusOnLoad: boolean }) {
  const { record, metadata, bytes } = snapshot;
  const [notice, setNotice] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (focusOnLoad) heading.current?.focus(); }, [focusOnLoad]);
  return <section aria-labelledby="catalog-record-heading">
    <h4 id="catalog-record-heading" tabIndex={-1} ref={heading}>Review version {record.version}</h4>
    <p>{record.state === "reviewed" ? "Human-reviewed source claims" : "Withdrawn — no active claim body"} · {time(record.created_at)}</p>
    <button type="button" className="pcb-tool" onClick={() => { saveCatalogBlob(new Blob([bytes], { type: "application/json" }), `component-spec-${record.revision_id}.json`); setNotice("Review downloaded. Its SHA-256 matches the saved snapshot."); }}>Download review record</button>
    {notice ? <p role="status">{notice}</p> : null}
    <details className="pcb-catalog-proof"><summary>Review identity and integrity</summary><dl className="pcb-document-facts"><dt>Review ID</dt><dd>{record.revision_id}</dd><dt>Reviewed by</dt><dd>{record.reviewed_by_user_id}</dd><dt>Saved SHA-256</dt><dd>{metadata.revision.record_sha256}</dd><dt>Saved size</dt><dd>{bytes.length.toLocaleString()} bytes</dd><dt>Previous SHA-256</dt><dd>{record.previous_sha256 ?? "First review"}</dd></dl></details>
    {record.review ? <ReviewedClaims record={record} review={record.review} /> : <><h5>Withdrawal reason</h5><p className="pcb-catalog-note">{record.withdrawal_reason}</p>{record.previous_revision_id ? <button type="button" className="pcb-tool" onClick={() => onPrevious(record.previous_revision_id!)}>Inspect preceding review</button> : null}</>}
  </section>;
}

function ReviewedClaims({ record, review }: { record: CatalogRecord; review: NonNullable<CatalogRecord["review"]> }) {
  const sources = new Map(review.sources.map(source => [source.document_id, source]));
  return <>
    <p className="pcb-assistant-notice">Source claims depend on their stated rating kind and conditions. This review does not establish applicability to the current board.</p>
    <h5>Reviewer note</h5><p className="pcb-catalog-note">{review.content.review_note}</p>
    <h5>Identity evidence</h5><Citations citations={review.content.identity_evidence} sources={sources} projectId={record.project_id} />
    <section aria-label="Reviewed attributes"><h5>Reviewed attributes</h5>
      {!review.content.attributes.length ? <p>No attribute values were reviewed in this version.</p> : review.content.attributes.map((attribute, index) => <CatalogAttributeView key={index} attribute={attribute} sources={sources} projectId={record.project_id} />)}
    </section>
    <section aria-label="Missing and ambiguous fields"><h5>Missing and ambiguous fields</h5>
      {!review.content.missing.length ? <p>No whole-key missing entries were recorded. Unlisted rating, bound or condition scopes remain unreviewed.</p> : <ul>{review.content.missing.map(item => <li key={item.key}><strong>{label(item.key)}</strong> · {label(item.reason)}<p className="pcb-catalog-note">{item.note}</p></li>)}</ul>}
    </section>
    <section aria-label="Pinned review sources"><h5>Pinned review sources</h5>
      {review.sources.map(source => {
        const reference = review.content.sources.find(item => item.document_id === source.document_id)!;
        return <article className="pcb-catalog-source" key={source.document_id}><h6>{source.receipt.source_id} · {reference.document_revision}</h6><p>Retrieved {time(source.receipt.fetched_at)} · {source.document_pages} PDF pages</p><p className="pcb-catalog-url">{source.receipt.final_url}</p><SourcePdf source={source} projectId={record.project_id} />
          <details className="pcb-catalog-proof"><summary>Source provenance</summary><dl className="pcb-document-facts"><dt>PDF SHA-256</dt><dd>{source.receipt.sha256}</dd><dt>Original receipt</dt><dd>{source.receipt.status}</dd><dt>Parsed at</dt><dd>{time(source.parsed_at)}</dd><dt>Parser SHA-256</dt><dd>{source.parser_sha256}</dd><dt>Parse result SHA-256</dt><dd>{source.parse_result_sha256}</dd><dt>Source policy SHA-256</dt><dd>{source.receipt.source_policy_sha256}</dd></dl></details>
          <p>Document revision evidence</p><ul className="pcb-catalog-citations">{reference.revision_evidence.map((where, index) => <li key={index}><Citation source={source} projectId={record.project_id} where={where} /></li>)}</ul>
        </article>;
      })}
    </section>
  </>;
}

export function CatalogAttributeView({ attribute, sources, projectId }: { attribute: CatalogAttribute; sources: Map<string, CatalogSource>; projectId: string }) {
  const operators = { eq: "=", le: "≤", lt: "<", ge: "≥", gt: ">" };
  return <article className="pcb-catalog-attribute"><h6>{attribute.label}</h6><dl className="pcb-document-facts"><dt>Source value</dt><dd>{attribute.kind === "quantity" ? quantity(attribute.value, attribute.unit) : attribute.value}</dd><dt>Rating kind</dt><dd>{label(attribute.rating_kind)}</dd>{attribute.kind === "quantity" ? <><dt>Bound</dt><dd>{label(attribute.bound)}</dd></> : null}<dt>Condition scope</dt><dd>{label(attribute.conditions_status)}</dd></dl>
    {attribute.rating_kind === "absolute_maximum" ? <p className="pcb-assistant-notice">An absolute-maximum rating is not a recommended operating point.</p> : null}
    {attribute.rating_kind === "typical" ? <p className="pcb-analysis-hint">A typical value is not a guaranteed limit.</p> : null}
    {attribute.conditions_status === "partial" || attribute.conditions_status === "unspecified" ? <p className="pcb-assistant-notice">{attribute.conditions_status === "partial" ? "Only part of the operating conditions was reviewed." : "Operating conditions were not specified in this review."}</p> : null}
    {attribute.conditions.length ? <ul>{attribute.conditions.map((condition, index) => <li key={index}>{label(condition.key)} {condition.kind === "quantity" ? `${operators[condition.relation]} ${quantity(condition.value, condition.unit)}` : `: ${condition.value}`}</li>)}</ul> : null}
    <Citations citations={attribute.citations} sources={sources} projectId={projectId} />
  </article>;
}

function Citations({ citations, sources, projectId }: { citations: CatalogCitation[]; sources: Map<string, CatalogSource>; projectId: string }) {
  return <ul className="pcb-catalog-citations">{citations.map((item, index) => <li key={index}><Citation source={sources.get(item.document_id)!} projectId={projectId} where={item.location} /></li>)}</ul>;
}

function SourcePdf({ source, projectId }: { source: CatalogSource; projectId: string }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState("");
  const lifetime = useRef<AbortController | null>(null);
  useEffect(() => { const controller = new AbortController(); lifetime.current = controller; return () => { controller.abort(); lifetime.current = null; }; }, []);
  async function download() {
    const signal = lifetime.current?.signal;
    if (!signal || busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const blob = await catalogApi.sourcePdf(source, projectId, signal);
      if (signal.aborted) return;
      saveCatalogBlob(blob, `datasheet-${source.document_id}.pdf`); setNotice("Original PDF downloaded. Its SHA-256 matches the pinned source.");
    } catch (cause) { if (!signal.aborted) setError(message(cause)); }
    finally { if (!signal.aborted) setBusy(false); }
  }
  return <><button type="button" className="pcb-tool" disabled={busy} onClick={() => void download()}>{busy ? "Checking source PDF…" : "Download pinned PDF"}</button>{error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}{notice ? <p role="status">{notice}</p> : null}</>;
}

function Citation({ source, projectId, where }: { source: CatalogSource; projectId: string; where: CatalogLocation }) {
  const [window, setWindow] = useState<PageWindow | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const lifetime = useRef<AbortController | null>(null), text = useRef<HTMLPreElement>(null);
  useEffect(() => { const controller = new AbortController(); lifetime.current = controller; return () => { controller.abort(); lifetime.current = null; }; }, []);
  useEffect(() => { if (window) text.current?.focus(); }, [window]);
  async function inspect() {
    const signal = lifetime.current?.signal;
    if (!signal || busy || where.method !== "parsed_text") return;
    setBusy(true); setError(""); setWindow(null);
    try { const result = await catalogApi.sourceText(source, projectId, where, signal); if (!signal.aborted) setWindow(result); }
    catch (cause) { if (!signal.aborted) setError(message(cause)); }
    finally { if (!signal.aborted) setBusy(false); }
  }
  return <details className="pcb-catalog-citation"><summary>Page {where.page} · {where.section}</summary>
    {where.method === "parsed_text" ? <><blockquote className="pcb-catalog-note">{where.quote}</blockquote><button type="button" className="pcb-tool" disabled={busy} onClick={() => void inspect()}>{busy ? "Checking cited text…" : "Inspect cited text"}</button>
      {window ? <><p>Matched the pinned page hash and exact cited text. Showing {window.offset}–{window.next_offset ?? window.text_chars} of {window.text_chars} characters.</p><pre ref={text} tabIndex={0} onKeyDown={event => event.stopPropagation()} aria-label={`Source text page ${where.page}`} className="pcb-catalog-source-window"><mark>{where.quote}</mark>{window.text.slice(where.quote.length)}</pre></> : null}
    </> : <p>Visual review of the retained PDF page. No extracted text was cited.</p>}
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
  </details>;
}
