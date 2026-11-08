"use client";
import type { CatalogAttribute, CatalogCitation, CatalogCondition, CatalogMissing, CatalogRatingBounds } from "@/lib/assistant-catalog-contracts";
import { sameEvidence } from "@/lib/assistant-catalog-draft";
import { ReviewSelect, ReviewText } from "./assistant-catalog-form-controls";
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";

export const newQuantityClaim = (): CatalogAttribute => ({ kind: "quantity", key: "", label: "", value: "", unit: "", rating_kind: "informational", bound: "exact", conditions_status: "unspecified", conditions: [], citations: [] });
export const newTextClaim = (): CatalogAttribute => ({ kind: "text", key: "", label: "", value: "", rating_kind: "informational", conditions_status: "unspecified", conditions: [], citations: [] });
export type ClaimEditorHandle = { reveal: (index: number) => void };
export function ClaimEditorList({ value, pool, units, ratingBounds, onChange, ref }: { value: CatalogAttribute[]; pool: CatalogCitation[]; units: string[]; ratingBounds: CatalogRatingBounds; onChange: (value: CatalogAttribute[]) => void; ref?: Ref<ClaimEditorHandle> }) {
  const [expanded,setExpanded] = useState<number | null>(null), editing = useRef<HTMLFieldSetElement>(null);
  useImperativeHandle(ref,() => ({ reveal:setExpanded }),[]);
  useEffect(() => { if (expanded !== null) { editing.current?.focus(); editing.current?.scrollIntoView({ block:"start" }); } },[expanded]);
  return <section aria-label="Draft source claims"><h4>Source claims</h4>{value.map((attribute,index) => <fieldset key={index} ref={expanded === index ? editing : undefined} tabIndex={-1}><legend>Claim {index+1}</legend><p>{attribute.label || "Label not entered"} · {attribute.kind} · {attribute.rating_kind.replaceAll("_"," ")}</p><button type="button" className="pcb-tool" aria-expanded={expanded === index} onClick={() => setExpanded(expanded === index ? null : index)}>{expanded === index ? `Collapse claim ${index+1}` : `Edit claim ${index+1}`}</button>
    {expanded === index ? <ClaimFields value={attribute} pool={pool} units={units} ratingBounds={ratingBounds} onChange={next => onChange(value.map((item,i) => i === index ? next : item))} /> : null}
    <button type="button" className="pcb-tool" onClick={() => { setExpanded(current => current === index ? null : current !== null && current > index ? current-1 : current); onChange(value.filter((_,i) => i !== index)); }}>Remove claim {index+1}</button>
  </fieldset>)}<div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={value.length >= 64} onClick={() => { setExpanded(value.length); onChange([...value,newQuantityClaim()]); }}>Add quantity claim</button><button type="button" className="pcb-tool" disabled={value.length >= 64} onClick={() => { setExpanded(value.length); onChange([...value,newTextClaim()]); }}>Add text claim</button></div></section>;
}
export function EvidenceChoices({ title, pool, value, onChange, max = 8 }: { title: string; pool: CatalogCitation[]; value: CatalogCitation[]; onChange: (value: CatalogCitation[]) => void; max?: number }) {
  return <fieldset><legend>{title}</legend>{!pool.length ? <p>Capture source evidence first.</p> : pool.map((item, index) => {
    const checked = value.some(current => sameEvidence(item, current));
    return <label className="field" key={JSON.stringify(item)}><span><input type="checkbox" checked={checked} disabled={!checked && value.length >= max} onChange={event => onChange(event.target.checked ? [...value,item] : value.filter(current => !sameEvidence(item,current)))} /> Evidence {index+1} · page {item.location.page} · {item.location.section} · {item.document_id}</span></label>;
  })}<p>{value.length} / {max} selected</p></fieldset>;
}
export function ClaimFields({ value, pool, units, ratingBounds, onChange }: { value: CatalogAttribute; pool: CatalogCitation[]; units: string[]; ratingBounds: CatalogRatingBounds; onChange: (value: CatalogAttribute) => void }) {
  const edit = (change: Partial<CatalogAttribute>) => onChange({ ...value, ...change } as CatalogAttribute);
  const changeCondition = (index: number, next: CatalogCondition) => edit({ conditions: value.conditions.map((item,i) => i === index ? next : item) });
  return <>
    <ReviewText label="Claim key" value={value.key} onChange={key => edit({ key })} max={64} /><p>Use a stable key such as the parameter name, with lowercase letters, digits and underscores.</p>
    <ReviewText label="Claim label" value={value.label} onChange={label => edit({ label })} />
    <ReviewText label="Source value" value={value.value} literal={value.kind === "quantity"} multiline={value.kind === "text"} max={value.kind === "quantity" ? 38 : 2000} onChange={text => edit({ value: text })} />
    {value.kind === "quantity" ? <><ReviewSelect label="Source unit" value={value.unit} choices={units} onChange={unit => edit({ unit })} />
      <ReviewSelect label="Rating kind" value={value.rating_kind} choices={Object.keys(ratingBounds)} onChange={rating => { const kind = rating as typeof value.rating_kind; const bounds = ratingBounds[kind]; if (bounds?.length) edit({ rating_kind: kind, bound: bounds.includes(value.bound) ? value.bound : bounds[0] }); }} />
      <ReviewSelect label="Value bound" value={value.bound} choices={ratingBounds[value.rating_kind] ?? []} onChange={bound => edit({ bound: bound as typeof value.bound })} />
      <p>{value.rating_kind === "absolute_maximum" ? "Absolute maximum is not a recommended operating point." : value.rating_kind === "typical" ? "Typical values are not guaranteed limits." : "Choose the rating and bound stated by the source."}</p>
    </> : <p>Text claims are informational.</p>}
    <ReviewSelect label="Condition scope" value={value.conditions_status} choices={["complete", "partial", "unspecified", "not_applicable"]} onChange={status => { if (status) edit({ conditions_status: status as typeof value.conditions_status }); }} />
    <p>Complete/partial scopes require conditions. Unspecified/not applicable scopes require an empty condition list. Conditions are never silently removed.</p>
    {value.conditions.map((condition,index) => <fieldset key={index}><legend>Condition {index+1}</legend><ReviewText label="Condition key" value={condition.key} onChange={key => changeCondition(index,{ ...condition,key })} max={64} /><ReviewText label="Condition value" value={condition.value} onChange={text => changeCondition(index,{ ...condition,value:text })} literal={condition.kind === "quantity"} max={condition.kind === "quantity" ? 38 : 500} />
      {condition.kind === "quantity" ? <><ReviewSelect label="Condition relation" value={condition.relation} choices={["eq","lt","le","gt","ge"]} onChange={relation => changeCondition(index,{ ...condition, relation:relation as typeof condition.relation })} /><ReviewSelect label="Condition unit" value={condition.unit} choices={units} onChange={unit => changeCondition(index,{ ...condition,unit })} /></> : null}
      <button type="button" className="pcb-tool" onClick={() => edit({ conditions:value.conditions.filter((_,i) => i !== index) })}>Remove condition {index+1}</button>
    </fieldset>)}
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={value.conditions.length >= 16} onClick={() => edit({ conditions:[...value.conditions,{ kind:"quantity",key:"",relation:"eq",value:"",unit:"" }] })}>Add quantity condition</button><button type="button" className="pcb-tool" disabled={value.conditions.length >= 16} onClick={() => edit({ conditions:[...value.conditions,{ kind:"text",key:"",value:"" }] })}>Add text condition</button></div>
    <EvidenceChoices title="Claim evidence" pool={pool} value={value.citations} onChange={citations => edit({ citations })} />
  </>;
}
export function MissingFields({ value, onChange }: { value: CatalogMissing; onChange: (value: CatalogMissing) => void }) {
  return <><ReviewText label="Missing field key" value={value.key} onChange={key => onChange({ ...value,key })} max={64} /><ReviewSelect label="Missing field reason" value={value.reason} choices={["not_specified","not_reviewed","ambiguous","unreadable","not_applicable"]} onChange={reason => { if (reason) onChange({ ...value,reason:reason as typeof value.reason }); }} /><ReviewText label="Missing field note" value={value.note} onChange={note => onChange({ ...value,note })} multiline max={4000} /></>;
}
