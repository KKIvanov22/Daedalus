"use client";

import { memo, useState } from "react";
import type { EditAnalysisEvaluation, EditCalculationOutcome, EditPostCommitAnalysis, EditPreviewAnalysis, EditScenarioReference } from "@/lib/assistant-proposal-analysis-contracts";

const names={power:"Power estimates",thermal:"Thermal point estimates",trace:"Trace conductor estimates"};
const amount=(value:number|null|undefined)=>value==null?"Not calculated":String(value);

export const EditPreviewAnalyses=memo(function EditPreviewAnalyses({analyses,acknowledged,disabled,onAcknowledge}:{analyses:EditPreviewAnalysis[];acknowledged:string[];disabled:boolean;onAcknowledge:(hash:string,checked:boolean)=>void}){
  const [selected,setSelected]=useState(0),[page,setPage]=useState(0);
  const value=analyses[selected]??analyses[0];if(!value)return null;
  return <section aria-label="Requested scenario calculations" className="pcb-analysis-result">
    <h4>Requested scenario calculations</h4>
    <p>These are estimates from saved, user-supplied inputs. An unchanged operating point does not establish that it remains applicable after an edit. A scenario threshold is not a verified device rating.</p>
    <label className="field">Requested calculation<select aria-label="Requested calculation" value={selected} onChange={event=>{setSelected(Number(event.target.value));setPage(0);}}>{analyses.map((item,index)=><option key={item.evidence_sha256} value={index}>{index+1} · {names[item.request.analysis]} · {item.source.name}</option>)}</select></label>
    <Source value={value.source}/>
    {value.applicability_issues.length?<div className="pcb-assistant-notice"><p>The supplied scenario cannot be fully applied to the proposed snapshot:</p><ul>{value.applicability_issues.map((issue,index)=><li key={index}>{issue}</li>)}</ul></div>:null}
    <details><summary>Changes requiring an applicability review · {value.changed_fields.length}</summary>
      <p>Inspect exact before/proposed values in the proposal’s change list. This list identifies changed fields; it does not certify physical, thermal or electrical applicability.</p>
      <ul>{value.changed_fields.slice(page*20,page*20+20).map((item,index)=><li key={page*20+index}>{item.entity_type} · {item.label} · {item.field} · <code>{item.id}</code></li>)}</ul>
      {value.changed_fields.length>20?<div className="pcb-edit-actions"><button type="button" className="pcb-tool" disabled={!page} onClick={()=>setPage(value=>value-1)}>Previous applicability changes</button><span>Page {page+1} of {Math.ceil(value.changed_fields.length/20)}</span><button type="button" className="pcb-tool" disabled={(page+1)*20>=value.changed_fields.length} onClick={()=>setPage(value=>value+1)}>Next applicability changes</button></div>:null}
    </details>
    <Evaluation value={value.baseline} analysis={value.request.analysis} title="Baseline requested calculation"/>
    <Evaluation value={value.proposed} analysis={value.request.analysis} title="Proposed requested calculation"/>
    <details><summary>Calculation provenance</summary><dl className="pcb-document-facts"><dt>Analysis evidence SHA-256</dt><dd>{value.evidence_sha256}</dd><dt>Applicability review SHA-256</dt><dd>{value.applicability_sha256}</dd><dt>Calculation engine SHA-256</dt><dd>{value.baseline.engine_sha256}</dd><dt>Baseline snapshot SHA-256</dt><dd>{value.baseline.board_sha256}</dd><dt>Proposed snapshot SHA-256</dt><dd>{value.proposed.board_sha256}</dd></dl></details>
    <label className="pcb-assistant-consent"><input type="checkbox" aria-label={`Acknowledge requested calculation ${selected+1}`} checked={acknowledged.includes(value.evidence_sha256)} disabled={disabled} onChange={event=>onAcknowledge(value.evidence_sha256,event.target.checked)}/>I reviewed this saved scenario’s inputs, both results, missing inputs and unverified applicability after this edit.</label>
    <p role="status">Reviewed {analyses.filter(item=>acknowledged.includes(item.evidence_sha256)).length} of {analyses.length} requested calculations.</p>
  </section>;
});

export const EditPostCommitAnalyses=memo(function EditPostCommitAnalyses({analyses}:{analyses:EditPostCommitAnalysis[]}){
  const [selected,setSelected]=useState(0);const value=analyses[selected]??analyses[0];if(!value)return null;
  return <section aria-label="Saved revision scenario calculations" className="pcb-analysis-result"><h5>Requested calculations on the saved revision</h5>
    <p>These results were calculated again from the committed snapshot. They retain the approved user assumptions and their unverified applicability.</p>
    <label className="field">Saved revision calculation<select aria-label="Saved revision calculation" value={selected} onChange={event=>setSelected(Number(event.target.value))}>{analyses.map((item,index)=><option key={index} value={index}>{index+1} · {names[item.request.analysis]} · {item.source.name}</option>)}</select></label>
    <Source value={value.source}/><Evaluation value={value.evaluation} analysis={value.request.analysis} title="Actual saved revision calculation"/>
    <details><summary>Saved calculation provenance</summary><dl className="pcb-document-facts"><dt>Actual snapshot SHA-256</dt><dd>{value.evaluation.board_sha256}</dd><dt>Calculation engine SHA-256</dt><dd>{value.evaluation.engine_sha256}</dd></dl></details>
  </section>;
});

function Source({value}:{value:EditScenarioReference}){
  return <dl className="pcb-document-facts"><dt>Saved scenario</dt><dd>{value.name}</dd><dt>Source revision</dt><dd>{value.source_revision} · {value.source_revision_id}</dd><dt>Input provenance</dt><dd>User supplied and unverified</dd><dt>Scenario input SHA-256</dt><dd>{value.input_sha256}</dd><dt>Scenario identity</dt><dd>{value.scenario_id}</dd><dt>Saved scenario author</dt><dd>{value.author_user_id}</dd></dl>;
}

function Evaluation({value,analysis,title}:{value:EditAnalysisEvaluation;analysis:"power"|"thermal"|"trace";title:string}){
  return <section aria-label={title}><h5>{title}</h5><p>{value.complete?"All requested targets produced estimates. This is not a complete design evaluation.":"This requested calculation is incomplete. Missing or inapplicable inputs are listed below."}</p>
    <div className="pcb-analysis-table pcb-edit-calculation-table" role="region" tabIndex={0} aria-label={`${title} table`}><table><thead><tr><th scope="col">Target</th><th scope="col">Outcome</th><th scope="col">Dissipation (W)</th>{analysis==="thermal"?<><th scope="col">Junction estimate (°C)</th><th scope="col">User threshold</th></>:analysis==="trace"?<><th scope="col">Resistance (Ω)</th><th scope="col">Signed voltage drop (V)</th></>:null}</tr></thead>
      <tbody>{value.results.map(row=><tr key={row.target_id}><th scope="row">{row.component?.reference??row.target_id}</th><td>{row.status.replaceAll("_"," ")}</td><td>{amount(row.component?.dissipation_w??row.trace?.dissipation_w)}</td>{analysis==="thermal"?<><td>{amount(row.component?.junction_estimate_c)}</td><td>{row.component?.scenario_threshold_status?.replaceAll("_"," ")??"Not evaluated"}</td></>:analysis==="trace"?<><td>{amount(row.trace?.resistance_ohm)}</td><td>{amount(row.trace?.voltage_drop_v)}</td></>:null}</tr>)}</tbody></table></div>
    {value.results.map(row=><Inputs key={row.target_id} value={row}/>)}
    <ul>{value.limitations.map((text,index)=><li key={index}>{text}</li>)}</ul>
  </section>;
}

function Inputs({value}:{value:EditCalculationOutcome}){
  const data=value.component??value.trace;
  return <details><summary>Inputs and limitations · {value.component?.reference??value.target_id}</summary>
    {value.issues.length?<ul>{value.issues.map((text,index)=><li key={index}>{text}</li>)}</ul>:null}
    {data?.missing_inputs.length?<><p>Missing inputs:</p><ul>{data.missing_inputs.map((text,index)=><li key={index}>{text}</li>)}</ul></>:null}
    {data?.formula?<p>Formula: {data.formula}</p>:null}{value.component?.thermal_formula?<p>Thermal formula: {value.component.thermal_formula}</p>:null}
    {value.component?.scenario_threshold_margin_c!=null?<p>Margin to the user scenario threshold: {String(value.component.scenario_threshold_margin_c)} °C. Device rating compliance was not evaluated.</p>:null}
    {data?.inputs?<><p>Exact supplied operating inputs; field names carry units:</p><pre tabIndex={0}>{JSON.stringify(data.inputs,null,2)}</pre></>:null}
    {value.trace?<><p>Actual conductor geometry for this snapshot:</p><pre tabIndex={0}>{JSON.stringify({length_m:value.trace.length_m,width_m:value.trace.width_m,copper_thickness_nm:value.trace.copper_thickness_nm,thickness_source:value.trace.thickness_source},null,2)}</pre><p>Safe current capacity and impedance were not evaluated.</p></>:null}
    {data?.limitations.length?<ul>{data.limitations.map((text,index)=><li key={index}>{text}</li>)}</ul>:null}
  </details>;
}
