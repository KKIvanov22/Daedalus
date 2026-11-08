"use client";
import { useEffect, useRef, useState } from "react";
import { catalogApi } from "@/lib/assistant-catalog-api";
import type { CatalogCondition, CatalogConstraint, CatalogReviewOptions, CatalogSearchRequest, CatalogSearchResult } from "@/lib/assistant-catalog-contracts";
import { formMessage, ReviewSelect, ReviewText } from "./assistant-catalog-form-controls";

const initialConstraint = ():CatalogConstraint => ({kind:"quantity",key:"",rating_kind:"informational",bound:"exact",condition_scope:{status:"unspecified",conditions:[]},relation:"ge",value:"",unit:""});

export function CatalogSearchPanel({boardId,active,onInspect}:{boardId:string;active:boolean;onInspect:(part:string,revision:string)=>void}) {
  const [manufacturer,setManufacturer] = useState(""),[packageName,setPackage] = useState(""),[mpn,setMpn] = useState("");
  const [constraints,setConstraints] = useState<CatalogConstraint[]>([initialConstraint()]),[cursors,setCursors] = useState<string[]>([]),[pageSize,setPageSize] = useState(5);
  const [outcome,setOutcome] = useState<NonNullable<CatalogSearchRequest["outcome"]>>("all");
  const [options,setOptions] = useState<CatalogReviewOptions|null>(null),[optionsError,setOptionsError] = useState(""),[refresh,setRefresh] = useState(0);
  const [snapshot,setSnapshot] = useState<{scope:string;data:CatalogSearchResult}|null>(null),[error,setError] = useState<{scope:string;message:string}|null>(null),[busy,setBusy] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null),results = useRef<HTMLHeadingElement>(null),request = useRef<AbortController|null>(null);
  const scope = JSON.stringify([boardId,manufacturer,packageName,mpn,constraints,cursors,pageSize,outcome]);
  const data = snapshot?.scope === scope ? snapshot.data : null;
  useEffect(() => { if(active) { heading.current?.focus(); heading.current?.scrollIntoView({block:"start"}); } return () => request.current?.abort(); },[active,boardId]);
  useEffect(() => { if(data) { results.current?.focus(); results.current?.scrollIntoView({block:"start"}); } },[data]);
  useEffect(() => {
    if(!active) return;
    const controller = new AbortController();
    void catalogApi.options(boardId,controller.signal).then(value => { if(!controller.signal.aborted) { if(value.schema !== "component_spec_form/1" || value.units_version !== "catalog_units/1") throw new Error("Unsupported catalog metadata."); setOptions(value);setOptionsError(""); } }).catch(cause => {if(!controller.signal.aborted) setOptionsError(formMessage(cause));});
    return () => controller.abort();
  },[active,boardId,refresh]);
  async function load(nextCursors:string[] = []) {
    if(!active || !options) return;
    request.current?.abort();const controller = new AbortController();request.current=controller;
    const nextScope = JSON.stringify([boardId,manufacturer,packageName,mpn,constraints,nextCursors,pageSize,outcome]);
    setCursors(nextCursors);setSnapshot(null);setError(null);setBusy(true);
    try {
      const value = await catalogApi.search(boardId,{...(manufacturer ? {manufacturer} : {}),...(packageName ? {package:packageName} : {}),...(mpn ? {mpn_contains:mpn} : {}),constraints,outcome,limit:pageSize,...(nextCursors.length ? {cursor:nextCursors.at(-1)} : {})},controller.signal);
      if(controller.signal.aborted) return;
      if(value.schema !== "component_catalog_search/1" || value.selection_index !== "catalog_claims/1" || !value.classification_counts || value.project_id !== options.project_id) throw new Error("The search does not match this project or supported contract.");
      setSnapshot({scope:nextScope,data:value});
    } catch(cause) { if(!controller.signal.aborted) setError({scope:nextScope,message:formMessage(cause)}); }
    finally { if(request.current === controller) setBusy(false); }
  }
  function change(index:number,value:CatalogConstraint) {setConstraints(current => current.map((item,i) => i === index ? value : item));setCursors([]);}
  return <section hidden={!active} aria-labelledby="catalog-search-heading" className="pcb-catalog-review-editor">
    <h3 id="catalog-search-heading" ref={heading} tabIndex={-1}>Catalog constraint search</h3>
    <p>Test fully qualified human-reviewed source values. Met means these source predicates hold; it does not establish board applicability or recommend a part. Rating, bound and the whole condition scope must be chosen explicitly. Unspecified conditions remain unspecified.</p>
    <p>Select an outcome to search the claim index before loading source records. Counts include all outcomes in the identity scope; unknown claims never become matches. Pages follow newest identity creation first, and heads can change between reads.</p>
    {optionsError ? <p role="alert">{optionsError}</p> : null}<button type="button" className="pcb-tool" onClick={() => setRefresh(value => value+1)}>Reload search options</button>
    <fieldset disabled={busy || !options}><legend>Catalog search scope</legend>
      <ReviewText label="Search exact manufacturer (optional)" value={manufacturer} onChange={value => {setManufacturer(value);setCursors([]);}} />
      <ReviewText label="Search exact package (optional)" value={packageName} max={128} onChange={value => {setPackage(value);setCursors([]);}} />
      <ReviewText label="Search literal MPN substring (optional)" value={mpn} max={128} onChange={value => {setMpn(value);setCursors([]);}} />
      <ReviewSelect label="Search candidate outcome" value={outcome} choices={["all","met","not_met","unknown"]} onChange={value => {if(value) {setOutcome(value as typeof outcome);setCursors([]);}}} />
      <ReviewSelect label="Search page size" value={String(pageSize)} choices={["1","5","10"]} onChange={value => {if(["1","5","10"].includes(value)) {setPageSize(Number(value));setCursors([]);}}} />
      {constraints.map((constraint,index) => <fieldset key={index}><legend>Catalog constraint {index+1}</legend><ConstraintEditor value={constraint} options={options} onChange={value => change(index,value)} /><button type="button" className="pcb-tool" disabled={constraints.length <= 1} onClick={() => {setConstraints(current => current.filter((_,i) => i !== index));setCursors([]);}}>Remove catalog constraint {index+1}</button></fieldset>)}
      <button type="button" className="pcb-tool" disabled={constraints.length >= 8} onClick={() => {setConstraints(current => [...current,initialConstraint()]);setCursors([]);}}>Add catalog constraint</button>
      <button type="button" className="pcb-tool" onClick={() => void load()}>Search catalog constraints</button>
    </fieldset>
    {busy ? <p role="status">Scanning catalog source predicates…</p> : null}{error?.scope === scope ? <p role="alert">{error.message}</p> : null}
    {active && data ? <section aria-label="Catalog constraint search result"><h4 ref={results} tabIndex={-1}>Catalog scan: {data.scanned} {data.scanned === 1 ? "identity" : "identities"}</h4><p>Read began {new Date(data.read_started_at).toLocaleString()}. {data.complete ? "No older identities remain in the selected outcome after this page." : "More identities remain in the selected outcome; this page is not the complete search."} Order is creation time, without a preference ranking.</p>
      <p>Index observation for this identity scope: {data.classification_counts.total} total, {data.classification_counts.met} met, {data.classification_counts.not_met} not met, {data.classification_counts.unknown} unknown. Counts precede canonical record rechecks; concurrent head changes can withhold a selected candidate.</p>
      <h5>Requested source predicates</h5><ol>{data.query.constraints.map((item,index) => <li className="pcb-catalog-note" key={index}>{item.key} · {item.rating_kind}{item.kind === "quantity" ? ` · ${item.bound}` : ""} · {item.condition_scope.status} conditions · {item.relation} {item.value}{item.kind === "quantity" ? ` ${item.unit}` : ""}{item.condition_scope.conditions.length ? <details><summary>Requested conditions for constraint {index+1}</summary><ul>{item.condition_scope.conditions.map((condition,i) => <li key={i}>{condition.key}: {condition.kind === "quantity" ? `${condition.relation} ${condition.value} ${condition.unit}` : condition.value}</li>)}</ul></details> : null}</li>)}</ol>
      {!data.candidates.length ? <p>No identities in this page and identity scope.</p> : null}
      <ul className="pcb-document-list">{data.candidates.map(candidate => <li key={candidate.head.part_id}>
        <strong>{candidate.head.identity.manufacturer} · {candidate.head.identity.mpn} · {candidate.head.identity.package}: {candidate.status.replaceAll("_"," ")}</strong>
        <span>Observed head {candidate.head.state} · version {candidate.head.version}</span>
        <ul>{candidate.checks.map(check => <li key={check.constraint_index}>Constraint {check.constraint_index+1}: {check.status.replaceAll("_"," ")} ({check.reason.replaceAll("_"," ")}){check.observation ? <p>Source attribute {check.observation.attribute_index+1}: {check.observation.value}{check.observation.unit ? ` ${check.observation.unit}` : ""}{check.observation.canonical ? ` · canonical ${check.observation.canonical.value} ${check.observation.canonical.unit} (${check.observation.canonical.dimension})` : " · literal text"}</p> : null}</li>)}</ul>
        {candidate.record ? <><button type="button" className="pcb-tool" onClick={() => onInspect(candidate.record!.part_id,candidate.record!.revision_id)}>Inspect search review {candidate.head.identity.package}</button><details className="pcb-catalog-proof"><summary>Search review integrity</summary><p className="pcb-catalog-note">{candidate.record.revision_id} · SHA-256 {candidate.record.sha256}</p></details></> : <p>Values withheld because the head changed. Start a new search to inspect it.</p>}
      </li>)}</ul>
      <div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={busy || !cursors.length} onClick={() => void load(cursors.slice(0,-1))}>Newer search identities</button><button type="button" className="pcb-tool" disabled={busy || !data.next_cursor} onClick={() => {if(data.next_cursor) void load([...cursors,data.next_cursor]);}}>Older search identities</button></div>
    </section> : null}
  </section>;
}

function ConstraintEditor({value,options,onChange}:{value:CatalogConstraint;options:CatalogReviewOptions|null;onChange:(value:CatalogConstraint)=>void}) {
  const units = options?.units.map(item => item.unit) ?? [];
  const scope = value.condition_scope;
  return <>
    <ReviewSelect label="Constraint value type" value={value.kind} choices={["quantity","text"]} onChange={kind => onChange(kind === "text" ? {kind:"text",key:value.key,rating_kind:"informational",condition_scope:scope,relation:"eq",value:""} : {...initialConstraint(),key:value.key,condition_scope:scope})} />
    <ReviewText label="Constraint field key" value={value.key} max={64} onChange={key => onChange({...value,key})} />
    {value.kind === "quantity" ? <><ReviewSelect label="Constraint rating" value={value.rating_kind} choices={Object.keys(options?.rating_bounds ?? {})} onChange={rating => onChange({...value,rating_kind:rating as typeof value.rating_kind,bound:(options?.rating_bounds[rating as typeof value.rating_kind]?.[0] ?? "exact") as typeof value.bound})} /><ReviewSelect label="Constraint bound" value={value.bound} choices={options?.rating_bounds[value.rating_kind] ?? []} onChange={bound => onChange({...value,bound:bound as typeof value.bound})} /><ReviewSelect label="Constraint quantity relation" value={value.relation} choices={["eq","le","lt","ge","gt"]} onChange={relation => onChange({...value,relation:relation as typeof value.relation})} /><ReviewText label="Constraint quantity value" value={value.value} max={38} literal onChange={text => onChange({...value,value:text})} /><ReviewSelect label="Constraint quantity unit" value={value.unit} choices={units} onChange={unit => onChange({...value,unit})} /></> : <><p>Literal text claims are informational.</p><ReviewSelect label="Constraint text relation" value={value.relation} choices={["eq","ne"]} onChange={relation => onChange({...value,relation:relation as typeof value.relation})} /><ReviewText label="Constraint text value" value={value.value} max={2000} onChange={text => onChange({...value,value:text})} /></>}
    <ReviewSelect label="Constraint condition status" value={scope.status} choices={["complete","partial","unspecified","not_applicable"]} onChange={status => onChange({...value,condition_scope:{status:status as typeof scope.status,conditions:scope.conditions}})} />
    <p>Complete/partial scopes require conditions; unspecified/not applicable require none. Condition predicates must match the reviewed scope exactly.</p>
    {scope.conditions.map((condition,index) => <fieldset key={index}><legend>Search condition {index+1}</legend><SearchCondition value={condition} units={units} onChange={next => onChange({...value,condition_scope:{...scope,conditions:scope.conditions.map((item,i) => i === index ? next : item)}})} /><button type="button" className="pcb-tool" onClick={() => onChange({...value,condition_scope:{...scope,conditions:scope.conditions.filter((_,i) => i !== index)}})}>Remove search condition {index+1}</button></fieldset>)}
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={scope.conditions.length >= 16} onClick={() => onChange({...value,condition_scope:{...scope,conditions:[...scope.conditions,{kind:"quantity",key:"",relation:"eq",value:"",unit:""}]}})}>Add search quantity condition</button><button type="button" className="pcb-tool" disabled={scope.conditions.length >= 16} onClick={() => onChange({...value,condition_scope:{...scope,conditions:[...scope.conditions,{kind:"text",key:"",value:""}]}})}>Add search text condition</button></div>
  </>;
}

function SearchCondition({value,units,onChange}:{value:CatalogCondition;units:string[];onChange:(value:CatalogCondition)=>void}) {
  return <><ReviewText label="Search condition key" value={value.key} max={64} onChange={key => onChange({...value,key})} /><ReviewText label="Search condition value" value={value.value} max={value.kind === "quantity" ? 38 : 500} literal={value.kind === "quantity"} onChange={text => onChange({...value,value:text})} />{value.kind === "quantity" ? <><ReviewSelect label="Search condition relation" value={value.relation} choices={["eq","le","lt","ge","gt"]} onChange={relation => onChange({...value,relation:relation as typeof value.relation})} /><ReviewSelect label="Search condition unit" value={value.unit} choices={units} onChange={unit => onChange({...value,unit})} /></> : null}</>;
}
