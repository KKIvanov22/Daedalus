import assert from "node:assert/strict";
import test from "node:test";
import { randomUUID } from "node:crypto";
import { assertPreviewAnalyses, assertPostCommitAnalyses } from "./assistant-proposal-analysis-integrity.ts";
import type { EditPreviewAnalysis } from "./assistant-proposal-analysis-contracts";

function fixture(){
  const target=randomUUID(),scenario=randomUUID(),board=randomUUID(),revision=randomUUID();
  const scope={boardId:board,revisionId:revision,revision:4,baseHash:"1".repeat(64),previewHash:"2".repeat(64)};
  const request={analysis:"thermal" as const,scenario_id:scenario,target_ids:[target]};
  const component={component_id:target,reference:"R1",status:"estimated",missing_inputs:[],dissipation_w:0,inputs:{component_id:target,power:{model:"specified_dissipation",power_w:0},thermal:{ambient_c:0,theta_ja_c_per_w:10,junction_threshold_c:null,conditions:"Supplied"},source_note:"User supplied"},junction_estimate_c:0,thermal_limit_status:"not_evaluated",limitations:[]};
  const evaluation={phase:"baseline",board_sha256:scope.baseHash,engine_sha256:"3".repeat(64),results:[{target_id:target,status:"estimated",component,trace:null,issues:[]}],complete:true,limitations:[]};
  const value={request,source:{scenario_id:scenario,board_id:board,source_revision_id:revision,source_revision:4,author_user_id:randomUUID(),input_sha256:"4".repeat(64),name:"Saved assumptions",input_provenance:"user_supplied_unverified"},baseline:evaluation,proposed:{...structuredClone(evaluation),phase:"proposed",board_sha256:scope.previewHash},evidence_sha256:"5".repeat(64),applicability_sha256:"6".repeat(64),changed_fields:[],applicability_issues:[],applicability:"unverified_user_assumptions"} as unknown as EditPreviewAnalysis;
  return {value,scope,request};
}

test("paired estimates bind exact snapshot, scenario, target, phase and engine while preserving zero",()=>{
  const {value,scope,request}=fixture();
  assertPreviewAnalyses([value],[request],scope);
  for(const mutate of [
    (x:EditPreviewAnalysis)=>{x.source.source_revision_id=randomUUID();},
    (x:EditPreviewAnalysis)=>{x.source.source_revision++;},
    (x:EditPreviewAnalysis)=>{x.source.board_id=randomUUID();},
    (x:EditPreviewAnalysis)=>{x.proposed.board_sha256=scope.baseHash;},
    (x:EditPreviewAnalysis)=>{x.proposed.phase="baseline";},
    (x:EditPreviewAnalysis)=>{x.proposed.engine_sha256="9".repeat(64);},
    (x:EditPreviewAnalysis)=>{x.proposed.results[0].target_id=randomUUID();},
    (x:EditPreviewAnalysis)=>{x.proposed.results[0].component!.junction_estimate_c=null;},
    (x:EditPreviewAnalysis)=>{x.proposed.results[0].component!.dissipation_w=Infinity;},
    (x:EditPreviewAnalysis)=>{x.proposed.results[0].component!.inputs=null;},
    (x:EditPreviewAnalysis)=>{x.proposed.complete=false;},
  ]){const copy=structuredClone(value);mutate(copy);assert.throws(()=>assertPreviewAnalyses([copy],[request],scope));}
  assert.throws(()=>assertPreviewAnalyses([value],[{...request,target_ids:[randomUUID()]}],scope));
});

test("missing calculations cannot masquerade as complete estimates or drop explicit missing inputs",()=>{
  const {value,scope,request}=fixture();
  const row=value.proposed.results[0];row.status="insufficient_inputs";row.component!.status="insufficient_inputs";
  row.component!.inputs=null;row.component!.junction_estimate_c=null;row.component!.dissipation_w=null;row.component!.missing_inputs=["power"];
  value.proposed.complete=false;
  assertPreviewAnalyses([value],[request],scope);
  row.component!.missing_inputs=[];
  assert.throws(()=>assertPreviewAnalyses([value],[request],scope));
  row.component=null;row.status="not_applicable";row.issues=["Target removed"];
  assertPreviewAnalyses([value],[request],scope);
  row.issues=[];assert.throws(()=>assertPreviewAnalyses([value],[request],scope));
});

test("fresh saved results require the immediately preceding source revision and actual saved snapshot",()=>{
  const {value,scope}=fixture();
  const saved={request:value.request,source:value.source,evaluation:{...value.proposed,phase:"post_commit" as const,board_sha256:"7".repeat(64)}};
  const actual={boardId:scope.boardId,revision:5,hash:"7".repeat(64)};
  assertPostCommitAnalyses([saved],actual);
  assert.throws(()=>assertPostCommitAnalyses([saved],{...actual,revision:6}));
  assert.throws(()=>assertPostCommitAnalyses([saved],{...actual,hash:scope.previewHash}));
  assert.throws(()=>assertPostCommitAnalyses([saved,saved],actual));
});
