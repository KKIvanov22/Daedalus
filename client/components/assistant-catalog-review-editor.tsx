"use client";
import { useEffect, useRef, useState } from "react";
import { catalogApi, CatalogPreparationError } from "@/lib/assistant-catalog-api";
import { isCatalogUnitVersion } from "@/lib/assistant-catalog-contracts";
import type { CatalogCitation, CatalogResponse, CatalogReviewCheck, CatalogReviewIntent, CatalogReviewOptions, CatalogReviewSeed } from "@/lib/assistant-catalog-contracts";
import { removeEvidence, reviewEvidence, reviewIntent, sameEvidence } from "@/lib/assistant-catalog-draft";
import { ClientApiError } from "@/lib/client-api";
import { ClaimEditorList, EvidenceChoices, MissingFields, type ClaimEditorHandle } from "./assistant-catalog-claim-fields";
import { CatalogEvidenceBuilder, CatalogSourcePicker, ReviewSourcePdf } from "./assistant-catalog-source-picker";
import { focusReviewIssue, formMessage, issueLabel, ReviewText, useFormLifetime } from "./assistant-catalog-form-controls";

export function CatalogReviewEditor({ boardId, active, seed, onDiscard, onPublished, onInspect, onPrepared }: { boardId: string; active: boolean; seed: CatalogReviewSeed; onDiscard: () => void; onPrepared:()=>void; onPublished: (result: CatalogResponse) => void; onInspect: (partId: string, revisionId: string) => void }) {
  const [draft, setDraft] = useState(seed), [pool, setPool] = useState(() => reviewEvidence(seed.content));
  const [options, setOptions] = useState<CatalogReviewOptions | null>(null), [optionsError, setOptionsError] = useState(""), [optionsRefresh, setOptionsRefresh] = useState(0);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const [intent, setIntent] = useState<CatalogReviewIntent | null>(null), [check, setCheck] = useState<{ scope: string; result: CatalogReviewCheck } | null>(null);
  const [rebaseAck, setRebaseAck] = useState(false);
  const lifetime = useFormLifetime(active), heading = useRef<HTMLHeadingElement>(null), resultBox = useRef<HTMLDivElement>(null);
  const editor = useRef<HTMLElement>(null), claims = useRef<ClaimEditorHandle>(null);
  const scope = JSON.stringify([draft.expected_revision_id,draft.content]), result = check?.scope === scope ? check.result : null;
  const units = options?.units.map(item => item.unit) ?? [];
  const locked = busy || Boolean(intent);
  useEffect(() => { if (active) { heading.current?.focus(); heading.current?.scrollIntoView({ block:"start" }); } }, [active]);
  useEffect(() => { if (result) resultBox.current?.focus(); }, [result]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void catalogApi.options(boardId,controller.signal).then(value => {
      if (controller.signal.aborted) return;
      if (value.schema !== "component_spec_form/1" || !isCatalogUnitVersion(value.units_version) || !Array.isArray(value.rating_bounds?.informational) || !value.rating_bounds.informational.includes("exact")) throw new Error("This review form uses an unsupported or incomplete contract version.");
      setOptions(value); setOptionsError("");
    }).catch(cause => { if (!controller.signal.aborted) setOptionsError(formMessage(cause)); });
    return () => controller.abort();
  }, [boardId,active,optionsRefresh]);
  function edit(next: CatalogReviewSeed) {
    if (locked || JSON.stringify(next) === JSON.stringify(draft)) return;
    setDraft({ ...next,content:{ ...next.content,source_reviewed:false } }); setCheck(null); setRebaseAck(false); setError("");
  }
  function addEvidence(citation: CatalogCitation) {
    if (locked || pool.length >= 256 || !draft.content.sources.some(item => item.document_id === citation.document_id) || pool.some(item => sameEvidence(item,citation))) return;
    setPool([...pool,citation]); edit({ ...draft,content:{ ...draft.content,source_reviewed:false } });
  }
  async function preflight() {
    const signal = lifetime.current?.signal; if (!signal || busy || intent || !options) return;
    setBusy(true); setError(""); setRebaseAck(false); setCheck(null);
    try {
      const value = await catalogApi.check(boardId,draft.expected_revision_id,draft.content,signal);
      if (signal.aborted) return;
      if (value.schema !== "component_spec_check/1" || value.project_id !== options.project_id || value.expected_revision_id !== draft.expected_revision_id || value.publication !== "not_created" || value.admission_checked !== false) throw new Error("The preflight does not match this draft and project.");
      setCheck({ scope,result:value });
    } catch (cause) { if (!signal.aborted) setError(formMessage(cause)); }
    finally { setBusy(false); }
  }
  async function publish() {
    const signal = lifetime.current?.signal; if (!signal || busy || !intent && !result?.valid) return;
    setBusy(true); setError("");
    try {
      const pending = intent ?? reviewIntent(draft,crypto.randomUUID());
      if (!intent) setIntent(pending);
      const saved = await catalogApi.submit(boardId,{kind:"review",body:pending},signal,onPrepared);
      if (!signal.aborted) { setIntent(null); onPublished(saved); }
    } catch (cause) {
      if (!signal.aborted) {
        if (cause instanceof ClientApiError && ([409,413,422].includes(cause.status) || cause instanceof CatalogPreparationError && cause.status===429 && !intent)) { setIntent(null); setCheck(null); }
        if (cause instanceof ClientApiError && cause.status===410) { setIntent(null); setCheck(null);setDraft(current=>({...current,content:{...current.content,source_reviewed:false}}));onPrepared(); }
        setError(formMessage(cause));
      }
    } finally { setBusy(false); }
  }
  const content = draft.content;
  return <section ref={editor} className="pcb-catalog-review-editor" aria-labelledby="catalog-review-editor-heading">
    <h3 id="catalog-review-editor-heading" ref={heading} tabIndex={-1}>Author catalog review</h3>
    <p>{draft.expected_revision_id ? `Amend or restore exact head ${draft.expected_revision_id}.` : "Publish a new exact part identity."}{draft.copiedFrom ? ` Draft copied from review ${draft.copiedFrom}; every copied claim needs your fresh review.` : ""}</p>
    <p>Drafts stay in this open editor across catalog close/reopen. A full page reload discards an unpublished draft. Submitted requests are retained temporarily on the server for explicit recovery after reload. Source text and successful preflight do not certify a design.</p>
    <button type="button" className="pcb-tool" disabled={locked} onClick={() => { if (window.confirm("Discard this unpublished review draft?")) onDiscard(); }}>Discard review draft</button>
    {optionsError ? <p role="alert">{optionsError}</p> : null}<button type="button" className="pcb-tool" disabled={busy} onClick={() => setOptionsRefresh(value => value+1)}>Reload review form options</button>
    {!options ? <p>Loading review form options…</p> : null}
    <fieldset disabled={locked || !options}><legend>Source claims to review</legend>
      <fieldset><legend>Exact part identity</legend><ReviewText label="Manufacturer" value={content.identity.manufacturer} readOnly={draft.identityLocked} onChange={manufacturer => edit({ ...draft,content:{ ...content,identity:{ ...content.identity,manufacturer } } })} /><ReviewText label="Exact MPN" value={content.identity.mpn} max={128} readOnly={draft.identityLocked} onChange={mpn => edit({ ...draft,content:{ ...content,identity:{ ...content.identity,mpn } } })} /><ReviewText label="Exact package" value={content.identity.package} max={128} readOnly={draft.identityLocked} onChange={value => edit({ ...draft,content:{ ...content,identity:{ ...content.identity,package:value } } })} /></fieldset>
      {content.sources.length < 8 && options ? <CatalogSourcePicker boardId={boardId} projectId={options.project_id} active={active} sources={content.sources} onAdd={source => { if (!content.sources.some(item => item.document_id === source.document_id)) edit({ ...draft,content:{ ...content,sources:[...content.sources,source] } }); }} /> : null}
      {content.sources.map((source,index) => <fieldset key={source.document_id}><legend>Review source {index+1}</legend><p className="pcb-catalog-note">Document {source.document_id} · extraction {source.parse_id} · PDF SHA-256 {source.pdf_sha256}</p>
        <ReviewText label="Document revision" value={source.document_revision} onChange={document_revision => edit({ ...draft,content:{ ...content,sources:content.sources.map(item => item.document_id === source.document_id ? { ...item,document_revision } : item) } })} />
        {options ? <ReviewSourcePdf source={source} projectId={options.project_id} active={active} /> : null}
        <EvidenceChoices title="Document revision evidence" pool={pool.filter(item => item.document_id === source.document_id)} value={source.revision_evidence.map(location => ({ document_id:source.document_id,location }))} max={4} onChange={citations => edit({ ...draft,content:{ ...content,sources:content.sources.map(item => item.document_id === source.document_id ? { ...item,revision_evidence:citations.map(citation => citation.location) } : item) } })} />
        <button type="button" className="pcb-tool" onClick={() => { let next = content; for (const citation of pool.filter(item => item.document_id === source.document_id)) next = removeEvidence(next,citation); setPool(pool.filter(item => item.document_id !== source.document_id)); edit({ ...draft,content:{ ...next,sources:next.sources.filter(item => item.document_id !== source.document_id) } }); }}>Remove review source {index+1} and its evidence</button>
      </fieldset>)}
      {options && pool.length < 256 ? <CatalogEvidenceBuilder sources={content.sources} projectId={options.project_id} active={active} onAdd={addEvidence} /> : null}
      <section aria-label="Captured evidence"><h4>Captured evidence</h4><ul className="pcb-document-list">{pool.map((citation,index) => <li key={JSON.stringify(citation)}><span>Evidence {index+1} · page {citation.location.page} · {citation.location.section} · {citation.location.method}</span>{citation.location.method === "parsed_text" ? <blockquote className="pcb-catalog-note">{citation.location.quote}</blockquote> : <p>Visual retained-PDF review.</p>}<button type="button" className="pcb-tool" onClick={() => { setPool(pool.filter(item => !sameEvidence(item,citation))); edit({ ...draft,content:removeEvidence(content,citation) }); }}>Remove evidence {index+1} from this draft</button></li>)}</ul></section>
      <EvidenceChoices title="Exact identity evidence" pool={pool} value={content.identity_evidence} onChange={identity_evidence => edit({ ...draft,content:{ ...content,identity_evidence } })} />
      {options ? <ClaimEditorList ref={claims} value={content.attributes} pool={pool} units={units} ratingBounds={options.rating_bounds} onChange={attributes => edit({ ...draft,content:{ ...content,attributes } })} /> : null}
      <section aria-label="Draft missing fields"><h4>Missing fields</h4>{content.missing.map((item,index) => <fieldset key={index}><legend>Missing field {index+1}</legend><MissingFields value={item} onChange={value => edit({ ...draft,content:{ ...content,missing:content.missing.map((current,i) => i === index ? value : current) } })} /><button type="button" className="pcb-tool" onClick={() => edit({ ...draft,content:{ ...content,missing:content.missing.filter((_,i) => i !== index) } })}>Remove missing field {index+1}</button></fieldset>)}<button type="button" className="pcb-tool" disabled={content.missing.length >= 64} onClick={() => edit({ ...draft,content:{ ...content,missing:[...content.missing,{ key:"",reason:"not_reviewed",note:"" }] } })}>Add missing field</button></section>
      <ReviewText label="Reviewer note" value={content.review_note} onChange={review_note => edit({ ...draft,content:{ ...content,review_note } })} multiline max={4000} />
      <label className="field"><span><input data-review-ack type="checkbox" checked={content.source_reviewed} onChange={event => { setDraft({ ...draft,content:{ ...content,source_reviewed:event.target.checked } }); setCheck(null); }} /> I reviewed the retained PDF, exact identity, revisions, claims, units, conditions and cited evidence.</span></label>
      <button type="button" className="pcb-tool" onClick={() => void preflight()}>Check review draft</button>
    </fieldset>
    {result ? <div ref={resultBox} tabIndex={-1} role={result.valid ? "status" : "alert"} className="pcb-catalog-check"><h4>{result.valid ? "Draft source checks passed" : "Review draft needs attention"}</h4>{result.valid ? <p>Source binding passed. Publication still checks the current head and limits. No review has been saved.</p> : <><ul>{result.issues.map((issue,index) => <li key={index}><button type="button" className="pcb-tool" onClick={() => { const field = issue.path.indexOf("attributes"); if (field >= 0 && typeof issue.path[field+1] === "number") claims.current?.reveal(Number(issue.path[field+1])); window.requestAnimationFrame(() => { if (editor.current) focusReviewIssue(editor.current,issue.path); }); }}>{issueLabel(issue.path)}</button>: {issue.message}</li>)}</ul>{result.issues_truncated ? <p>Showing the first twenty issues. Correct these and check again.</p> : null}</>}
      {result.current_head && result.current_head.revision_id !== draft.expected_revision_id ? <div><p>Current record: version {result.current_head.version}, {result.current_head.state}.</p><button type="button" className="pcb-tool" onClick={() => onInspect(result.current_head!.part_id,result.current_head!.revision_id)}>Inspect conflicting current record</button><label className="field"><span><input type="checkbox" checked={rebaseAck} onChange={event => setRebaseAck(event.target.checked)} /> I inspected this current record and will review my complete draft against it.</span></label><button type="button" className="pcb-tool" disabled={!rebaseAck || locked} onClick={() => edit({ ...draft,expected_revision_id:result.current_head!.revision_id,identityLocked:true })}>Use inspected head as draft base</button></div> : null}
    </div> : null}
    {intent ? <p className="pcb-assistant-notice">Publication is unconfirmed. Check this same saved request before editing or starting another review.</p> : null}
    {error ? <p role="alert" className="pcb-assistant-error">{error}</p> : null}
    <button type="button" className="pcb-tool" disabled={busy || !intent && !result?.valid} onClick={() => void publish()}>{busy ? "Checking review…" : intent ? "Check saved review publication" : "Publish reviewed claims"}</button>
  </section>;
}
