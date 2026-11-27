import type { EditAnalysisEvaluation, EditAnalysisRequest, EditPostCommitAnalysis, EditPreviewAnalysis, EditScenarioReference } from "./assistant-proposal-analysis-contracts";

const uuid=(value:unknown)=>typeof value==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
const sha=(value:unknown)=>typeof value==="string"&&/^[0-9a-f]{64}$/.test(value);
const strings=(value:unknown)=>Array.isArray(value)&&value.length<=64&&value.every(item=>typeof item==="string");
function fail():never {throw new Error("Requested analysis evidence does not match its saved scenario, targets and exact snapshot.");}
const sameRequest=(left:EditAnalysisRequest,right:EditAnalysisRequest)=>left.analysis===right.analysis&&left.scenario_id===right.scenario_id&&left.target_ids.join(",")===right.target_ids.join(",");

function request(value:EditAnalysisRequest){
  if(!value||!["power","thermal","trace"].includes(value.analysis)||!uuid(value.scenario_id)||!Array.isArray(value.target_ids)||!value.target_ids.length||value.target_ids.length>20||!value.target_ids.every(uuid)||new Set(value.target_ids).size!==value.target_ids.length)fail();
}
function source(value:EditScenarioReference,scope:{boardId:string;revision:number;revisionId?:string},selected:EditAnalysisRequest){
  request(selected);
  if(!value||value.scenario_id!==selected.scenario_id||value.board_id!==scope.boardId||value.source_revision!==scope.revision||!Number.isSafeInteger(value.source_revision)||
    ![value.scenario_id,value.board_id,value.source_revision_id,value.author_user_id].every(uuid)||scope.revisionId!==undefined&&value.source_revision_id!==scope.revisionId||
    !sha(value.input_sha256)||typeof value.name!=="string"||!value.name.length||value.input_provenance!=="user_supplied_unverified")fail();
}
function evaluation(value:EditAnalysisEvaluation,phase:EditAnalysisEvaluation["phase"],hash:string,selected:EditAnalysisRequest,scenarioHash:string){
  if(!value||value.phase!==phase||value.board_sha256!==hash||!sha(value.engine_sha256)||!strings(value.limitations)||typeof value.complete!=="boolean"||
    !Array.isArray(value.results)||value.results.length!==selected.target_ids.length||value.complete!==value.results.every(row=>row.status==="estimated"))fail();
  for(const [index,row] of value.results.entries()){
    if(!row||row.target_id!==selected.target_ids[index]||!["estimated","insufficient_inputs","not_applicable"].includes(row.status)||!strings(row.issues))fail();
    if(row.status==="not_applicable"){if(row.component!=null||row.trace!=null||!row.issues.length)fail();continue;}
    const data=selected.analysis==="trace"?row.trace:row.component;
    if(!data||data.status!==row.status||!strings(data.missing_inputs)||!strings(data.limitations))fail();
    if(selected.analysis==="trace"){
      if(row.component!=null||!row.trace||row.trace.trace_id!==row.target_id||!uuid(row.trace.net_id)||!uuid(row.trace.layer_id)||row.trace.scenario_sha256!==scenarioHash||row.trace.current_capacity_status!=="not_evaluated"||row.trace.impedance_status!=="not_evaluated")fail();
    }else if(row.trace!=null||!row.component||row.component.component_id!==row.target_id||typeof row.component.reference!=="string"||row.component.thermal_limit_status!==null&&row.component.thermal_limit_status!=="not_evaluated")fail();
    if(row.status==="estimated"){
      if(data.missing_inputs.length||!data.inputs||data.dissipation_w==null)fail();
      if(selected.analysis==="trace"){
        const trace=row.trace!;
        if(trace.resistance_ohm==null||trace.voltage_drop_v==null||trace.length_m<=0||trace.width_m<=0||trace.copper_thickness_nm==null||!Number.isSafeInteger(trace.copper_thickness_nm)||trace.copper_thickness_nm<=0||trace.inputs?.trace_id!==row.target_id)fail();
      }else {
        const component=row.component!;
        if(!component.inputs?.power||component.inputs.component_id!==row.target_id)fail();
        if(selected.analysis==="thermal"&&(component.junction_estimate_c==null||!component.inputs.thermal))fail();
      }
    }else if(!data.missing_inputs.length)fail();
    for(const field of ["dissipation_w","load_loss_w","ground_loss_w","delivered_output_w","junction_estimate_c","temperature_rise_c","scenario_threshold_margin_c","length_m","width_m","copper_thickness_nm","resistance_ohm","voltage_drop_v"]){
      const number=(data as unknown as Record<string,unknown>)[field];if(number!=null&&(typeof number!=="number"||!Number.isFinite(number)))fail();
    }
  }
}

export function assertPreviewAnalyses(values:EditPreviewAnalysis[]|undefined,requests:EditAnalysisRequest[]|undefined,scope:{boardId:string;revisionId:string;revision:number;baseHash:string;previewHash:string}){
  if(values===undefined&&(!requests||requests.length===0))return;
  if(!Array.isArray(values)||!Array.isArray(requests)||values.length!==requests.length||values.length>16)fail();
  const seen=new Set<string>();
  for(const [index,value] of values.entries()){
    request(requests[index]);
    source(value.source,{boardId:scope.boardId,revisionId:scope.revisionId,revision:scope.revision},value.request);
    if(!sameRequest(value.request,requests[index])||!sha(value.evidence_sha256)||seen.has(value.evidence_sha256)||!sha(value.applicability_sha256)||
      value.applicability!=="unverified_user_assumptions"||!strings(value.applicability_issues)||!Array.isArray(value.changed_fields)||value.changed_fields.length>10000||
      !value.changed_fields.every(row=>uuid(row.id)&&typeof row.label==="string"&&typeof row.field==="string"&&["component","trace","net","layer","net_class","board"].includes(row.entity_type)))fail();
    seen.add(value.evidence_sha256);
    evaluation(value.baseline,"baseline",scope.baseHash,value.request,value.source.input_sha256);
    evaluation(value.proposed,"proposed",scope.previewHash,value.request,value.source.input_sha256);
    if(value.baseline.engine_sha256!==value.proposed.engine_sha256)fail();
  }
}

export function assertPostCommitAnalyses(values:EditPostCommitAnalysis[]|undefined,scope:{boardId:string;revision:number;hash:string}){
  if(values===undefined)return;
  if(!Array.isArray(values)||values.length>16)fail();
  const seen=new Set<string>();
  for(const value of values){
    source(value.source,{boardId:scope.boardId,revision:scope.revision-1},value.request);
    const identity=JSON.stringify(value.request);if(seen.has(identity))fail();seen.add(identity);
    evaluation(value.evaluation,"post_commit",scope.hash,value.request,value.source.input_sha256);
  }
}
