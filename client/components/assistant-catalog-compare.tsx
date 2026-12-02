"use client";
import { useEffect,useRef,useState } from "react";
import { catalogApi } from "@/lib/assistant-catalog-api";
import { isCatalogUnitVersion } from "@/lib/assistant-catalog-contracts";
import type { CatalogComparisonField,CatalogComparisonResult,CatalogHistory,CatalogPage,CatalogPart,CatalogReviewOptions } from "@/lib/assistant-catalog-contracts";
import { CatalogConditionsEditor } from "./assistant-catalog-conditions";
import { formMessage,ReviewSelect,ReviewText } from "./assistant-catalog-form-controls";

type Entry={id:string;part:CatalogPart;revisionId:string;version:number;historical:boolean};
const initialField=():CatalogComparisonField=>({kind:"quantity",key:"",rating_kind:"informational",bound:"exact",condition_scope:{status:"unspecified",conditions:[]},preference:"none"});
const text=(value:string)=>value.replaceAll("_"," ");

export function CatalogComparisonPanel({boardId,active,onInspect}:{boardId:string;active:boolean;onInspect:(part:string,revision:string,sha?:string,project?:string)=>void}) {
  const [entries,setEntries]=useState<Entry[]>([]),[fields,setFields]=useState<CatalogComparisonField[]>([initialField()]);
  const [mpn,setMpn]=useState(""),[cursors,setCursors]=useState<string[]>([]),[refresh,setRefresh]=useState(0);
  const [page,setPage]=useState<{scope:string;value:CatalogPage}|null>(null),[listError,setListError]=useState<{scope:string;message:string}|null>(null);
  const [options,setOptions]=useState<CatalogReviewOptions|null>(null),[optionsError,setOptionsError]=useState("");
  const [snapshot,setSnapshot]=useState<{scope:string;value:CatalogComparisonResult}|null>(null),[error,setError]=useState<{scope:string;message:string}|null>(null),[busy,setBusy]=useState(false);
  const request=useRef<AbortController|null>(null),heading=useRef<HTMLHeadingElement>(null),resultHeading=useRef<HTMLHeadingElement>(null);
  const before=cursors.at(-1),listScope=JSON.stringify([boardId,mpn,before,refresh]);
  const queryScope=JSON.stringify([boardId,entries,fields]),data=snapshot?.scope===queryScope?snapshot.value:null;
  const currentPage=page?.scope===listScope?page.value:null;
  useEffect(()=>{if(active){heading.current?.focus();heading.current?.scrollIntoView({block:"start"});}return()=>request.current?.abort();},[active,boardId]);
  useEffect(()=>{if(data){resultHeading.current?.focus();resultHeading.current?.scrollIntoView({block:"start"});}},[data]);
  useEffect(()=>{
    if(!active)return;const controller=new AbortController();
    void catalogApi.options(boardId,controller.signal).then(value=>{if(!controller.signal.aborted){if(value.schema!=="component_spec_form/1"||!isCatalogUnitVersion(value.units_version))throw new Error("Unsupported catalog comparison metadata.");setOptions(value);setOptionsError("");}}).catch(cause=>{if(!controller.signal.aborted)setOptionsError(formMessage(cause));});
    return()=>controller.abort();
  },[active,boardId,refresh]);
  useEffect(()=>{
    if(!active)return;const controller=new AbortController();
    void catalogApi.list(boardId,"all",before,controller.signal,{mpn}).then(value=>{if(!controller.signal.aborted){setPage({scope:listScope,value});setListError(null);}}).catch(cause=>{if(!controller.signal.aborted)setListError({scope:listScope,message:formMessage(cause)});});
    return()=>controller.abort();
  },[active,boardId,before,mpn,listScope]);
  function selected(part:string,revision:string,except?:string){return entries.some(item=>item.id!==except&&item.part.part_id===part&&item.revisionId===revision);}
  function add(part:CatalogPart,revisionId=part.head_revision_id,version=part.version,historical=false){if(entries.length<4&&!selected(part.part_id,revisionId))setEntries(current=>[...current,{id:crypto.randomUUID(),part,revisionId,version,historical}]);}
  function update(id:string,value:Entry){setEntries(current=>current.map(item=>item.id===id?value:item));}
  async function compare(){
    if(!active||!options)return;
    request.current?.abort();const controller=new AbortController();request.current=controller;
    setBusy(true);setSnapshot(null);setError(null);
    try{
      const value=await catalogApi.compare(boardId,{candidates:entries.map(item=>({part_id:item.part.part_id,revision_id:item.revisionId,...(!item.historical?{expected_head_revision_id:item.part.head_revision_id}:{})})),fields},controller.signal);
      if(controller.signal.aborted)return;
      if(value.schema!=="component_spec_comparison/1"||value.project_id!==options.project_id)throw new Error("Comparison does not match this project or supported contract.");
      setSnapshot({scope:queryScope,value});
    }catch(cause){if(!controller.signal.aborted)setError({scope:queryScope,message:formMessage(cause)});}
    finally{if(request.current===controller)setBusy(false);}
  }
  return <section hidden={!active} aria-labelledby="catalog-comparison-heading" className="pcb-catalog-review-editor">
    <h3 id="catalog-comparison-heading" ref={heading} tabIndex={-1}>Compare reviewed specifications</h3>
    <p>Choose two to four exact review pins and fully qualified fields. Source values and deltas do not certify a replacement, pinout, package equivalence or board applicability. Lower/higher preferences apply only when explicitly requested; missing preferred fields prevent a dominance conclusion.</p>
    {optionsError?<p role="alert">{optionsError}</p>:null}<button type="button" className="pcb-tool" onClick={()=>setRefresh(value=>value+1)}>Reload comparison choices</button>
    <fieldset disabled={busy||!options}><legend>Comparison candidates</legend>
      <ReviewText label="Comparison exact MPN filter (optional)" value={mpn} max={128} onChange={value=>{setMpn(value);setCursors([]);}} />
      {listError?.scope===listScope?<p role="alert">{listError.message}</p>:null}
      {!currentPage&&!listError?<p>Loading comparison identities…</p>:null}
      <ul className="pcb-document-list">{currentPage?.parts.map(part=><li key={part.part_id}><span>{part.identity.manufacturer} · {part.identity.mpn} · {part.identity.package} · {part.state} · version {part.version}</span><button type="button" className="pcb-tool" disabled={entries.length>=4||selected(part.part_id,part.head_revision_id)} aria-label={`Add comparison part ${part.part_id}`} onClick={()=>add(part)}>Add {part.identity.mpn} ({part.identity.package})</button></li>)}</ul>
      {currentPage&&!currentPage.parts.length?<p>No exact comparison identities on this page.</p>:null}
      <div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={!cursors.length} onClick={()=>setCursors(current=>current.slice(0,-1))}>Newer comparison identities</button><button type="button" className="pcb-tool" disabled={!currentPage?.next_cursor} onClick={()=>{if(currentPage?.next_cursor)setCursors(current=>[...current,currentPage.next_cursor!]);}}>Older comparison identities</button></div>
      {entries.map((entry,index)=><fieldset key={entry.id}><legend>Compared candidate {index+1}</legend><p>{entry.part.identity.manufacturer} · {entry.part.identity.mpn} · {entry.part.identity.package} · selected version {entry.version} ({entry.historical?"explicit historical pin":"fenced observed head"})</p>
        <CandidateHistory entry={entry} active={active} projectId={options?.project_id} disabled={busy} canAdd={entries.length<4} selected={selected} onUpdate={value=>update(entry.id,value)} onAdd={(rid,version)=>add(entry.part,rid,version,true)} />
        <button type="button" className="pcb-tool" onClick={()=>setEntries(current=>current.filter(item=>item.id!==entry.id))}>Remove comparison candidate {index+1}</button>
      </fieldset>)}
    </fieldset>
    <fieldset disabled={busy||!options}><legend>Qualified comparison fields</legend>{fields.map((field,index)=><fieldset key={index}><legend>Comparison field {index+1}</legend><ComparisonFieldEditor value={field} options={options} onChange={value=>setFields(current=>current.map((item,i)=>i===index?value:item))} /><button type="button" className="pcb-tool" disabled={fields.length<=1} onClick={()=>setFields(current=>current.filter((_,i)=>i!==index))}>Remove comparison field {index+1}</button></fieldset>)}
      <button type="button" className="pcb-tool" disabled={fields.length>=8} onClick={()=>setFields(current=>[...current,initialField()])}>Add comparison field</button>
      <button type="button" className="pcb-tool" disabled={entries.length<2} onClick={()=>void compare()}>Compare pinned specifications</button>
    </fieldset>
    {busy?<p role="status">Comparing pinned source claims…</p>:null}{error?.scope===queryScope?<p role="alert">{error.message}</p>:null}
    {active&&data?<section aria-label="Specification comparison result"><h4 ref={resultHeading} tabIndex={-1}>Comparison: {text(data.frontier_status)}</h4><p>Read began {new Date(data.read_started_at).toLocaleString()}. Pins are immutable; each head is an observation and may advance after reading. Preference conclusions cover only the explicitly preferred numeric fields.</p>
      {data.preferred_frontier?<p>Source preference frontier: {data.preferred_frontier.map(index=>`candidate ${index+1}`).join(", ")}. This is not a list of certified replacements.</p>:<p>No preference frontier was established.</p>}
      <ol>{data.fields.map((field,index)=><li className="pcb-catalog-note" key={index}>{field.key}: {field.rating_kind}{field.kind==="quantity"?` · ${field.bound} · preference ${field.preference}${field.target_unit?` · display ${field.target_unit}`:""}`:" · literal text"} · {field.condition_scope.status} conditions<details><summary>Requested comparison conditions {index+1}</summary><pre>{JSON.stringify(field.condition_scope.conditions,null,2)}</pre></details></li>)}</ol>
      <ul className="pcb-document-list">{data.candidates.map((candidate,index)=><li key={`${candidate.requested.part_id}:${candidate.requested.revision_id}`}>
        <strong>Candidate {index+1}: {candidate.current_head.identity.mpn} · {candidate.current_head.identity.package} · {text(candidate.status)}</strong><span>{candidate.record?`Pinned version ${candidate.record.version} · ${candidate.is_current?"head at read":"historical; later head exists"}`:"Claims withheld; the observed head changed"} · current observed head {candidate.current_head.state} version {candidate.current_head.version}</span>
        {candidate.record?<button type="button" className="pcb-tool" onClick={()=>onInspect(candidate.record!.part_id,candidate.record!.revision_id,candidate.record!.sha256,data.project_id)}>Inspect comparison candidate {index+1}</button>:null}
        <ul>{candidate.cells.map(cell=><li key={cell.field_index}><strong>{data.fields[cell.field_index].key}: {text(cell.status)}</strong>{cell.observation?<><p>Source attribute {cell.observation.attribute_index+1}: {cell.observation.value}{cell.observation.unit?` ${cell.observation.unit}`:" (literal text)"}</p>{cell.converted_value!==null?<p>Derived display value: {cell.converted_value} {data.fields[cell.field_index].kind==="quantity"?(data.fields[cell.field_index] as Extract<CatalogComparisonField,{kind:"quantity"}>).target_unit:""}</p>:null}<details><summary>Original source conditions for field {cell.field_index+1}</summary><pre>{JSON.stringify(cell.source_scope,null,2)}</pre></details></>:null}{cell.declared_missing?<p>{text(cell.declared_missing.reason)}: {cell.declared_missing.note}</p>:null}</li>)}</ul>
      </li>)}</ul>
      <section aria-label="Source preference tradeoffs"><h5>Pairwise source comparisons</h5>{data.pairs.map(pair=><section key={`${pair.left_index}:${pair.right_index}`}><h6>Candidate {pair.left_index+1} versus {pair.right_index+1}: {text(pair.preference_result)}</h6><ul>{pair.fields.map(field=><li className="pcb-catalog-note" key={field.field_index}>{data.fields[field.field_index].key}: {text(field.relation)} ({text(field.reason)}); preference {text(field.preference_result)}{field.left_minus_right?<p>Derived left minus right: {field.left_minus_right.value} {field.left_minus_right.unit} · {field.left_minus_right.dimension}</p>:null}</li>)}</ul></section>)}</section>
    </section>:null}
  </section>;
}

function ComparisonFieldEditor({value,options,onChange}:{value:CatalogComparisonField;options:CatalogReviewOptions|null;onChange:(value:CatalogComparisonField)=>void}){
  const units=options?.units.map(item=>item.unit)??[];
  return <><ReviewSelect label="Comparison value type" value={value.kind} choices={["quantity","text"]} onChange={kind=>onChange(kind==="text"?{kind:"text",key:value.key,rating_kind:"informational",condition_scope:value.condition_scope,preference:"none"}:{...initialField(),key:value.key,condition_scope:value.condition_scope})} /><ReviewText label="Comparison field key" value={value.key} max={64} onChange={key=>onChange({...value,key})} />
    {value.kind==="quantity"?<><ReviewSelect label="Comparison rating" value={value.rating_kind} choices={Object.keys(options?.rating_bounds??{})} onChange={kind=>onChange({...value,rating_kind:kind as typeof value.rating_kind,bound:(options?.rating_bounds[kind as typeof value.rating_kind]?.[0]??"exact") as typeof value.bound})} /><ReviewSelect label="Comparison bound" value={value.bound} choices={options?.rating_bounds[value.rating_kind]??[]} onChange={bound=>onChange({...value,bound:bound as typeof value.bound})} /><ReviewSelect label="Comparison display unit (optional)" value={value.target_unit??""} choices={units} onChange={target_unit=>onChange({...value,target_unit:target_unit||undefined})} /><ReviewSelect label="Comparison numeric preference" value={value.preference} choices={["none","lower","higher"]} onChange={preference=>onChange({...value,preference:preference as typeof value.preference})} /></>:<p>Literal text is informational and has no numeric preference.</p>}
    <CatalogConditionsEditor value={value.condition_scope} units={units} prefix="Comparison" statusLabel="Comparison condition status" onChange={condition_scope=>onChange({...value,condition_scope})} />
  </>;
}

function CandidateHistory({entry,active,projectId,disabled,canAdd,selected,onUpdate,onAdd}:{entry:Entry;active:boolean;projectId?:string;disabled:boolean;canAdd:boolean;selected:(part:string,revision:string,except?:string)=>boolean;onUpdate:(value:Entry)=>void;onAdd:(revision:string,version:number)=>void}){
  const [open,setOpen]=useState(false),[cursors,setCursors]=useState<string[]>([]),[page,setPage]=useState<{scope:string;value:CatalogHistory}|null>(null),[error,setError]=useState("");
  const before=cursors.at(-1),scope=JSON.stringify([entry.part.part_id,before,entry.part.head_revision_id]);
  const current=page?.scope===scope?page.value:null;
  const refreshing=useRef<AbortController|null>(null);
  useEffect(()=>()=>refreshing.current?.abort(),[active]);
  useEffect(()=>{
    if(!active||!open)return;const controller=new AbortController();
    void catalogApi.history(entry.part.part_id,before,controller.signal).then(value=>{if(!controller.signal.aborted){setPage({scope,value});setError("");}}).catch(cause=>{if(!controller.signal.aborted)setError(formMessage(cause));});
    return()=>controller.abort();
  },[active,open,entry.part.part_id,before,scope]);
  async function latest(){
    refreshing.current?.abort();const controller=new AbortController();refreshing.current=controller;
    try{const part=await catalogApi.part(entry.part.part_id,controller.signal);if(controller.signal.aborted)return;if(part.part_id!==entry.part.part_id||part.project_id!==projectId)throw new Error("Comparison identity does not match this project.");onUpdate({...entry,part,revisionId:part.head_revision_id,version:part.version,historical:false});setError("");}
    catch(cause){if(!controller.signal.aborted)setError(formMessage(cause));}
  }
  return <><div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={disabled} onClick={()=>void latest()}>Read latest comparison head</button><button type="button" className="pcb-tool" aria-expanded={open} onClick={()=>setOpen(value=>!value)}>{open?"Hide comparison review history":"Choose comparison review history"}</button></div>
    {error?<p role="alert">{error}</p>:null}
    {open?<><p>Selecting a historical pin is an explicit historical read; it does not restore withdrawn current claims.</p><ul className="pcb-document-list">{current?.revisions.map(row=><li key={row.revision_id}><span>Version {row.version} · {row.state} · {new Date(row.created_at).toLocaleString()}</span><button type="button" className="pcb-tool" disabled={disabled||selected(entry.part.part_id,row.revision_id,entry.id)} onClick={()=>{refreshing.current?.abort();onUpdate({...entry,revisionId:row.revision_id,version:row.version,historical:row.revision_id!==entry.part.head_revision_id});}}>Use {row.revision_id===entry.part.head_revision_id?"observed head":"historical"} version {row.version}</button><button type="button" className="pcb-tool" disabled={disabled||!canAdd||selected(entry.part.part_id,row.revision_id)} onClick={()=>onAdd(row.revision_id,row.version)}>Add version {row.version} as separate candidate</button></li>)}</ul><div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={!cursors.length} onClick={()=>setCursors(value=>value.slice(0,-1))}>Newer comparison reviews</button><button type="button" className="pcb-tool" disabled={!current?.next_cursor} onClick={()=>{if(current?.next_cursor)setCursors(value=>[...value,current.next_cursor!]);}}>Older comparison reviews</button></div></>:null}
  </>;
}
