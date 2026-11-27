"use client";

import { useEffect, useState } from "react";
import { assistantApi } from "@/lib/assistant-api";
import { assistantRequest } from "@/lib/assistant-request";
import type { ScenarioSummary } from "@/lib/assistant-analysis-contracts";
import type { EditAnalysisRequest } from "@/lib/assistant-proposal-analysis-contracts";

type Target={id:string;label:string};
type Page={scenario_id:string;section:string;rows:{component_id?:string;trace_id?:string;reference?:string|null}[];next_cursor:string|null;complete:boolean;input_provenance:string};
const names={power:"Power estimates",thermal:"Thermal point estimates",trace:"Trace conductor estimates"};
const identity=(value:EditAnalysisRequest)=>`${value.analysis}:${value.scenario_id}:${[...value.target_ids].sort().join(",")}`;

export function EditAnalysisPicker({boardId,revision,disabled,value,onChange}:{boardId:string;revision:number;disabled:boolean;value:EditAnalysisRequest[];onChange:(value:EditAnalysisRequest[])=>void}){
  const [open,setOpen]=useState(false),[scenarios,setScenarios]=useState<ScenarioSummary[]|null>(null),[scenario,setScenario]=useState("");
  const [kind,setKind]=useState<EditAnalysisRequest["analysis"]>("thermal"),[cursor,setCursor]=useState<string|null>(null),[cursors,setCursors]=useState<(string|null)[]>([]);
  const [targets,setTargets]=useState<Target[]>([]),[selected,setSelected]=useState<string[]>([]),[next,setNext]=useState<string|null>(null);
  const [loading,setLoading]=useState(false),[error,setError]=useState("");
  const [retry,setRetry]=useState(0);
  useEffect(()=>{
    if(!open||disabled)return;const controller=new AbortController();
    void assistantApi.scenarios(boardId,revision,controller.signal).then(result=>{if(!controller.signal.aborted){setScenarios(result.data.scenarios);setError("");}}).catch(cause=>{if(!controller.signal.aborted)setError(cause instanceof Error?cause.message:"Unable to load saved scenarios.");});
    return()=>controller.abort();
  },[open,disabled,boardId,revision,retry]);
  useEffect(()=>{
    if(!open||disabled||!scenario)return;const controller=new AbortController();
    const section=kind==="trace"?"traces":"components";
    void(async()=>{
      setLoading(true);setError("");
      try{
        const result=await assistantRequest<{status:string;data:Page}>(`/boards/${boardId}/tools`,{expected_rev:revision,tool:"get_scenario_inputs",scenario_id:scenario,scenario_section:section,target:null,sources_only:false,cursor,limit:10},controller.signal);
        if(controller.signal.aborted)return;
        if(!["ok","partial"].includes(result.status)||result.data.scenario_id!==scenario||result.data.section!==section||result.data.input_provenance!=="user_supplied_unverified"||!Array.isArray(result.data.rows)||result.data.rows.length>10||typeof result.data.complete!=="boolean"||result.data.complete!==(result.data.next_cursor===null)||result.data.next_cursor!==null&&(typeof result.data.next_cursor!=="string"||!result.data.next_cursor.length||result.data.next_cursor.length>2048))throw new Error("The saved input page does not match this scenario.");
        const rows=result.data.rows.map(row=>{const id=section==="traces"?row.trace_id:row.component_id;if(typeof id!=="string"||!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id))throw new Error("A saved input has no exact target identity.");return {id,label:row.reference??id};});
        setTargets(rows);setNext(result.data.next_cursor);
      }catch(cause){if(!controller.signal.aborted){setTargets([]);setNext(null);setError(cause instanceof Error?cause.message:"Unable to load saved inputs.");}}
      finally{if(!controller.signal.aborted)setLoading(false);}
    })();return()=>controller.abort();
  },[open,disabled,scenario,kind,cursor,boardId,revision,retry]);
  function reset(){setCursor(null);setCursors([]);setSelected([]);setTargets([]);setNext(null);}
  const proposed:EditAnalysisRequest={analysis:kind,scenario_id:scenario,target_ids:selected};
  const duplicate=value.some(item=>identity(item)===identity(proposed));
  return <details onToggle={event=>setOpen(event.currentTarget.open)}><summary>Request scenario calculations for this undo</summary>
    <p>Optional point estimates use unchanged inputs already saved for the current revision. To use earlier inputs, close this review and explicitly review “Reuse saved scenario” first. No operating values or applicability are inferred.</p>
    {error?<div><p role="alert">{error}</p><button type="button" className="pcb-tool" disabled={disabled||loading} onClick={()=>setRetry(value=>value+1)}>Retry saved calculation inputs</button></div>:null}
    {open&&!disabled&&!scenarios&&!error?<p role="status">Loading saved scenarios…</p>:null}
    {scenarios?.length===0?<p>No scenario is saved for this revision. Save operating inputs or explicitly reuse an earlier scenario before requesting calculations.</p>:null}
    <fieldset disabled={disabled||!scenarios?.length}><legend>Requested calculations</legend>
      <label className="field">Saved calculation scenario<select aria-label="Saved calculation scenario" value={scenario} onChange={event=>{setScenario(event.target.value);reset();}}><option value="">Choose a saved scenario</option>{scenarios?.map(item=><option key={item.scenario_id} value={item.scenario_id}>{item.name}</option>)}</select></label>
      <label className="field">Calculation type<select aria-label="Calculation type" value={kind} onChange={event=>{setKind(event.target.value as EditAnalysisRequest["analysis"]);reset();}}>{Object.entries(names).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
      {scenario?<><p>Select up to 20 exact saved operating targets. Missing power or thermal parameters will be reported as missing.</p>
        {loading?<p role="status">Loading operating targets…</p>:<ul className="pcb-edit-list">{targets.map(target=><li key={target.id}><label className="pcb-assistant-consent"><input type="checkbox" aria-label={`Calculate ${target.label}`} checked={selected.includes(target.id)} disabled={!selected.includes(target.id)&&selected.length>=20} onChange={event=>{const checked=event.target.checked;setSelected(value=>checked?[...value,target.id]:value.filter(id=>id!==target.id));}}/>{target.label} · <code>{target.id}</code></label></li>)}</ul>}
        {!loading&&!targets.length?<p>This scenario has no {kind==="trace"?"trace":"component"} operating targets on this page.</p>:null}
        <div className="pcb-edit-actions"><button type="button" className="pcb-tool" disabled={loading||!cursors.length} onClick={()=>{setCursor(cursors.at(-1)??null);setCursors(value=>value.slice(0,-1));}}>Previous operating targets</button><button type="button" className="pcb-tool" disabled={loading||!next} onClick={()=>{setCursors(value=>[...value,cursor]);setCursor(next);}}>Next operating targets</button><span>{selected.length} targets selected</span></div>
        <button type="button" className="pcb-tool" disabled={loading||!selected.length||value.length>=16||duplicate} onClick={()=>{onChange([...value,proposed]);setSelected([]);}}>Add requested calculation</button>{duplicate?<p>This exact calculation is already requested.</p>:null}
      </>:null}
      {value.length?<ul className="pcb-edit-list">{value.map((item,index)=><li key={identity(item)}>{names[item.analysis]} · {scenarios?.find(source=>source.scenario_id===item.scenario_id)?.name??item.scenario_id} · {item.target_ids.length} targets <button type="button" className="pcb-tool" onClick={()=>onChange(value.filter((_,position)=>position!==index))}>Remove calculation {index+1}</button></li>)}</ul>:null}
    </fieldset>
  </details>;
}
