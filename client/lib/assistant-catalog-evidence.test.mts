import assert from "node:assert/strict";
import test from "node:test";
import { catalogEvidenceLabel,catalogEvidenceRecords } from "./assistant-catalog-evidence.ts";
import type { AssistantEvidence } from "./assistant-contracts.ts";

const board="00000000-0000-0000-0000-000000000001",project="00000000-0000-0000-0000-000000000002",part="00000000-0000-0000-0000-000000000003",revision="00000000-0000-0000-0000-000000000004";
function evidence():AssistantEvidence {return {call_id:"actual-call",tool:"get_component_specs",duration_ms:1,result:{schema:"dcp/1.0",kind:"tool_result",call_id:"actual-call",board_id:board,rev:1,status:"ok",evidence:[],warnings:[],data:{schema:"catalog_tool/1",project_id:project,catalog_records:[{part_id:part,revision_id:revision,sha256:"a".repeat(64),mpn:"Exact part",version:2,state:"reviewed"}]}}};}

test("catalog evidence opens only server-scoped pinned UUID/hash references",()=>{
  const run=evidence();
  assert.deepEqual(catalogEvidenceRecords(run,board),[{partId:part,revisionId:revision,sha256:"a".repeat(64),mpn:"Exact part",version:2,projectId:project}]);
  assert.deepEqual(catalogEvidenceRecords(run,part),[]);
  for(const mutate of [(value:AssistantEvidence)=>{value.tool="finish_answer";},(value:AssistantEvidence)=>{value.result.status="failed";},(value:AssistantEvidence)=>{value.result.data.project_id="foreign";},(value:AssistantEvidence)=>{value.result.data.catalog_records=[{part_id:"javascript:alert(1)"}];},(value:AssistantEvidence)=>{value.result.data.catalog_records=Array(6).fill({});}]) {
    const value=evidence();mutate(value);assert.deepEqual(catalogEvidenceRecords(value,board),[]);
  }
  const duplicate=evidence();(duplicate.result.data.catalog_records as unknown[]).push((duplicate.result.data.catalog_records as unknown[])[0]);
  assert.equal(catalogEvidenceRecords(duplicate,board).length,1);
});

test("source buttons distinguish full identities and retain explicit legacy pin identity",()=>{
  const run=evidence(),entry=(run.result.data.catalog_records as Record<string,unknown>[])[0];
  const legacy=catalogEvidenceRecords(run,board)[0];
  assert.ok(catalogEvidenceLabel(legacy).includes(part));
  Object.assign(entry,{manufacturer:"Publisher",package:"Package A"});
  const a=catalogEvidenceRecords(run,board)[0];entry.package="Package B";
  const b=catalogEvidenceRecords(run,board)[0];
  assert.notEqual(catalogEvidenceLabel(a),catalogEvidenceLabel(b));
  assert.ok(catalogEvidenceLabel(a).includes("Publisher · Package A"));
  for(const invalid of [undefined,"","🧪".repeat(129),42]){
    entry.package=invalid;assert.deepEqual(catalogEvidenceRecords(run,board),[]);
  }
});
