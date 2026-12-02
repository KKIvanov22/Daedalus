"use client";
import { useEffect, useRef, useState } from "react";
import { catalogApi } from "@/lib/assistant-catalog-api";
import { isCatalogUnitVersion } from "@/lib/assistant-catalog-contracts";
import type { CatalogCondition, CatalogFieldFilter, CatalogLookupHead, CatalogLookupRequest, CatalogLookupResult, CatalogReviewOptions } from "@/lib/assistant-catalog-contracts";
import { CatalogAttributeView } from "./assistant-catalog-record";
import { formMessage, ReviewSelect, ReviewText } from "./assistant-catalog-form-controls";

export function CatalogLookupPanel({ boardId, active, onInspect }: { boardId:string; active:boolean; onInspect:(part:string,revision:string)=>void }) {
  const [mpn,setMpn] = useState(""),[manufacturer,setManufacturer] = useState(""),[packageName,setPackage] = useState("");
  const [fields,setFields] = useState<CatalogFieldFilter[]>([]),[selected,setSelected] = useState<CatalogLookupHead|null>(null),[cursors,setCursors] = useState<string[]>([]);
  const [options,setOptions] = useState<CatalogReviewOptions|null>(null),[refresh,setRefresh] = useState(0),[optionsError,setOptionsError] = useState("");
  const [snapshot,setSnapshot] = useState<{scope:string;data:CatalogLookupResult}|null>(null),[error,setError] = useState<{scope:string;message:string}|null>(null),[busy,setBusy] = useState(false);
  const request = useRef<AbortController|null>(null),heading = useRef<HTMLHeadingElement>(null),resultHeading = useRef<HTMLHeadingElement>(null);
  const scope = JSON.stringify([mpn,manufacturer,packageName,fields,selected,cursors]);
  const data = snapshot?.scope === scope ? snapshot.data : null;
  const currentError = error?.scope === scope ? error.message : "";
  useEffect(() => { if (active) { heading.current?.focus(); heading.current?.scrollIntoView({block:"start"}); } return () => request.current?.abort(); },[active]);
  useEffect(() => { if (data) { resultHeading.current?.focus(); resultHeading.current?.scrollIntoView({block:"start"}); } },[data]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void catalogApi.options(boardId,controller.signal).then(value => { if (!controller.signal.aborted) { if (value.schema !== "component_spec_form/1" || !isCatalogUnitVersion(value.units_version) || !value.rating_bounds) throw new Error("Unsupported catalog form metadata."); setOptions(value); setOptionsError(""); } }).catch(cause => { if (!controller.signal.aborted) setOptionsError(formMessage(cause)); });
    return () => controller.abort();
  },[boardId,active,refresh]);
  async function load(nextSelected = selected, nextCursors = cursors) {
    if (!active || !options) return;
    request.current?.abort(); const controller = new AbortController(); request.current = controller;
    const nextScope = JSON.stringify([mpn,manufacturer,packageName,fields,nextSelected,nextCursors]);
    const query: CatalogLookupRequest = { selector:nextSelected ? {kind:"part",part_id:nextSelected.part_id} : {kind:"mpn",mpn,...(manufacturer ? {manufacturer} : {}),...(packageName ? {package:packageName} : {})}, field_filter:fields,limit:10,...(nextSelected ? {expected_head_revision_id:nextSelected.revision_id} : nextCursors.length ? {before:nextCursors.at(-1)} : {}) };
    setSelected(nextSelected); setCursors(nextCursors); setBusy(true); setError(null); setSnapshot(null);
    try {
      const value = await catalogApi.lookup(boardId,query,controller.signal);
      if (controller.signal.aborted) return;
      if (value.schema !== "component_spec_lookup/1" || value.project_id !== options.project_id) throw new Error("The lookup does not match this project or supported contract.");
      setSnapshot({scope:nextScope,data:value});
    } catch (cause) { if (!controller.signal.aborted) setError({scope:nextScope,message:formMessage(cause)}); }
    finally { if (request.current === controller) setBusy(false); }
  }
  const units = options?.units.map(item => item.unit) ?? [];
  const sources = new Map(data?.provenance?.sources.map(item => [item.document_id,item]) ?? []);
  return <section hidden={!active} aria-labelledby="catalog-lookup-heading" className="pcb-catalog-review-editor">
    <h3 id="catalog-lookup-heading" ref={heading} tabIndex={-1}>Catalog specification lookup</h3><p>Exact identity matching only. Empty field filters return all reviewed fields; unlisted keys and rating/condition scopes remain unreviewed. Values do not establish applicability to a board.</p>
    {optionsError ? <p role="alert">{optionsError}</p> : null}<button type="button" className="pcb-tool" onClick={() => setRefresh(value => value+1)}>Reload lookup options</button>
    <fieldset disabled={busy || !options}><legend>Lookup scope</legend>
      <ReviewText label="Lookup exact MPN" value={mpn} max={128} readOnly={Boolean(selected)} onChange={value => {setMpn(value);setCursors([]);}} />
      <ReviewText label="Lookup manufacturer (optional)" value={manufacturer} readOnly={Boolean(selected)} onChange={value => {setManufacturer(value);setCursors([]);}} />
      <ReviewText label="Lookup exact package (optional)" value={packageName} max={128} readOnly={Boolean(selected)} onChange={value => {setPackage(value);setCursors([]);}} />
      {selected ? <><p>Selected exact identity: {selected.identity.manufacturer} · {selected.identity.mpn} · {selected.identity.package}</p><button type="button" className="pcb-tool" onClick={() => {setSelected(null);setCursors([]);}}>Return to MPN selection</button></> : null}
      {fields.map((field,index) => <fieldset key={index}><legend>Lookup field {index+1}</legend><LookupField value={field} units={units} options={options} onChange={value => setFields(current => current.map((item,i) => i === index ? value : item))} /><button type="button" className="pcb-tool" onClick={() => setFields(current => current.filter((_,i) => i !== index))}>Remove lookup field {index+1}</button></fieldset>)}
      <button type="button" className="pcb-tool" disabled={fields.length >= 16} onClick={() => setFields(current => [...current,{key:""}])}>Add lookup field</button>
      <button type="button" className="pcb-tool" disabled={!selected && !mpn} onClick={() => void load(selected,[])}>Read catalog specifications</button>
    </fieldset>
    {busy ? <p role="status">Reading pinned catalog specifications…</p> : null}{currentError ? <p role="alert">{currentError}</p> : null}
    {active && data ? <section aria-label="Catalog lookup result"><h4 ref={resultHeading} tabIndex={-1}>Lookup result: {data.status.replaceAll("_"," ")}</h4><p>Read began {new Date(data.read_started_at).toLocaleString()}. This result pins an immutable review; head metadata can advance after the read.</p>
      {data.status === "not_found" ? <p>No exact identity matched. No family, case or package alias was substituted.</p> : null}
      {data.status === "ambiguous" ? <><p>{data.candidate_count} exact-MPN identities match. Choose an exact identity before reading claims.</p><ul className="pcb-document-list">{data.candidates.map(item => <li key={item.part_id}><span>{item.identity.manufacturer} · {item.identity.mpn} · {item.identity.package} · {item.state} · version {item.version}</span><button type="button" className="pcb-tool" disabled={busy} aria-label={`Choose lookup identity ${item.part_id}`} onClick={() => void load(item,[])}>Choose {item.identity.package}</button></li>)}</ul><div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={busy || !cursors.length} onClick={() => void load(null,cursors.slice(0,-1))}>Newer lookup identities</button><button type="button" className="pcb-tool" disabled={busy || !data.next_cursor} onClick={() => {if(data.next_cursor) void load(null,[...cursors,data.next_cursor]);}}>Older lookup identities</button></div></> : null}
      {data.status === "head_changed" ? <><p>The head changed. Claims were withheld; explicitly read the latest observed head.</p>{data.current_head ? <button type="button" className="pcb-tool" onClick={() => void load(data.current_head,[])}>Read latest observed head</button> : <button type="button" className="pcb-tool" onClick={() => void load(null,[])}>Restart exact lookup</button>}</> : null}
      {data.record ? <><h5>{data.record.identity.manufacturer} · {data.record.identity.mpn} · {data.record.identity.package}</h5><p>Review version {data.record.version} · {data.selection.replaceAll("_"," ")} · {data.is_current ? "head at lookup" : "historical; a later head exists"}</p><p>Observed head state: {data.current_head?.state}</p><button type="button" className="pcb-tool" onClick={() => onInspect(data.record!.part_id,data.record!.revision_id)}>Inspect pinned lookup review</button><details className="pcb-catalog-proof"><summary>Lookup record integrity</summary><p className="pcb-catalog-note">Review {data.record.revision_id} · SHA-256 {data.record.sha256}</p></details></> : null}
      {data.status === "withdrawn" ? <p className="pcb-assistant-notice">Current claims are withdrawn. No previous values were substituted.</p> : null}
      <ul className="pcb-document-list">{data.fields.map((field,index) => <li key={index}><strong>{field.request.key}: {field.status.replaceAll("_"," ")}</strong><span>Requested rating: {field.request.rating_kind ?? "all reviewed rating kinds"} · bound: {field.request.bound ?? "all reviewed bounds"} · conditions: {field.request.condition_scope?.status ?? "all reviewed scopes"}</span>
        {field.declared_missing_index !== null ? <p className="pcb-catalog-note">{data.declared_missing[field.declared_missing_index].reason.replaceAll("_"," ")}: {data.declared_missing[field.declared_missing_index].note}</p> : null}
        {field.conversions.map(item => <p key={item.attribute_index}>Attribute {item.attribute_index+1}: {item.reason ? `conversion unavailable (${item.reason.replaceAll("_"," ")})` : `${item.value} ${field.request.target_unit} (derived conversion; source value retained below)`}</p>)}
      </li>)}</ul>
      {data.attributes.map(item => <section key={item.index} aria-label={`Lookup attribute ${item.index+1}`}><p className="pcb-catalog-note">Field {item.attribute.key} · attribute {item.index+1}{item.canonical ? ` · canonical ${item.canonical.value} ${item.canonical.unit} · ${item.canonical.dimension}` : " · informational text"}</p><CatalogAttributeView attribute={item.attribute} sources={sources} projectId={data.project_id} /></section>)}
      {!data.fields.length && data.declared_missing.length ? <section><h5>Declared missing fields</h5><ul>{data.declared_missing.map(item => <li key={item.key}>{item.key} · {item.reason.replaceAll("_"," ")}<p className="pcb-catalog-note">{item.note}</p></li>)}</ul></section> : null}
      {data.provenance ? <details className="pcb-catalog-proof"><summary>Lookup source provenance</summary><p>Human-reviewed source claims · reviewed {new Date(data.provenance.reviewed_at).toLocaleString()} · {data.provenance.units_version}</p><p className="pcb-catalog-note">{data.provenance.review_note}</p><ul>{data.provenance.sources.map(item => <li key={item.document_id} className="pcb-catalog-note">{item.receipt.source_id} · {data.provenance!.source_references.find(ref => ref.document_id === item.document_id)?.document_revision} · original receipt {item.receipt.status} · PDF SHA-256 {item.receipt.sha256}</li>)}</ul></details> : null}
    </section> : null}
  </section>;
}

function LookupField({ value, units, options, onChange }: { value:CatalogFieldFilter; units:string[]; options:CatalogReviewOptions|null; onChange:(value:CatalogFieldFilter)=>void }) {
  const bounds = value.rating_kind ? options?.rating_bounds[value.rating_kind] ?? [] : [...new Set(Object.values(options?.rating_bounds ?? {}).flat())];
  return <><ReviewText label="Lookup field key" value={value.key} max={64} onChange={key => onChange({...value,key})} /><ReviewSelect label="Lookup rating (empty means all)" value={value.rating_kind ?? ""} choices={Object.keys(options?.rating_bounds ?? {})} onChange={kind => onChange({...value,rating_kind:kind as CatalogFieldFilter["rating_kind"] || undefined,bound:undefined})} /><ReviewSelect label="Lookup bound (empty means all)" value={value.bound ?? ""} choices={bounds} onChange={bound => onChange({...value,bound:bound as CatalogFieldFilter["bound"] || undefined})} /><ReviewSelect label="Convert to unit (optional)" value={value.target_unit ?? ""} choices={units} onChange={target_unit => onChange({...value,target_unit:target_unit || undefined})} />
    <ReviewSelect label="Lookup condition scope (empty means all)" value={value.condition_scope?.status ?? ""} choices={["complete","partial","unspecified","not_applicable"]} onChange={status => onChange({...value,condition_scope:status ? {status:status as NonNullable<CatalogFieldFilter["condition_scope"]>["status"],conditions:value.condition_scope?.conditions ?? []} : undefined})} />
    {value.condition_scope ? <><p>Conditions match their complete canonical scope exactly. Complete/partial scopes require conditions; unspecified/not applicable scopes require none.</p>{value.condition_scope.conditions.map((condition,index) => <fieldset key={index}><legend>Lookup condition {index+1}</legend><LookupCondition value={condition} units={units} onChange={next => onChange({...value,condition_scope:{...value.condition_scope!,conditions:value.condition_scope!.conditions.map((item,i) => i === index ? next : item)}})} /><button type="button" className="pcb-tool" onClick={() => onChange({...value,condition_scope:{...value.condition_scope!,conditions:value.condition_scope!.conditions.filter((_,i) => i !== index)}})}>Remove lookup condition {index+1}</button></fieldset>)}<div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={value.condition_scope.conditions.length >= 16} onClick={() => onChange({...value,condition_scope:{...value.condition_scope!,conditions:[...value.condition_scope!.conditions,{kind:"quantity",key:"",relation:"eq",value:"",unit:""}]}})}>Add lookup quantity condition</button><button type="button" className="pcb-tool" disabled={value.condition_scope.conditions.length >= 16} onClick={() => onChange({...value,condition_scope:{...value.condition_scope!,conditions:[...value.condition_scope!.conditions,{kind:"text",key:"",value:""}]}})}>Add lookup text condition</button></div></> : null}
  </>;
}
function LookupCondition({value,units,onChange}:{value:CatalogCondition;units:string[];onChange:(value:CatalogCondition)=>void}) {
  return <><ReviewText label="Lookup condition key" value={value.key} max={64} onChange={key => onChange({...value,key})} /><ReviewText label="Lookup condition value" value={value.value} max={value.kind === "quantity" ? 38 : 500} literal={value.kind === "quantity"} onChange={text => onChange({...value,value:text})} />{value.kind === "quantity" ? <><ReviewSelect label="Lookup condition relation" value={value.relation} choices={["eq","le","lt","ge","gt"]} onChange={relation => onChange({...value,relation:relation as typeof value.relation})} /><ReviewSelect label="Lookup condition unit" value={value.unit} choices={units} onChange={unit => onChange({...value,unit})} /></> : null}</>;
}
