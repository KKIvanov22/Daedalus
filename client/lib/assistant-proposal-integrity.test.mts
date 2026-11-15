import assert from "node:assert/strict";
import test from "node:test";
import { randomUUID } from "node:crypto";
import { decodeEditRecovery, assertEditCommitResult, parseEditJson, editDigest, verifyEditArtifact } from "./assistant-proposal-integrity.ts";
import type { EditArtifact, EditReceipt, EditTransaction } from "./assistant-proposal-contracts";

test("commit recovery contains only exact identity fields and stays account/board scoped",()=>{
  const value={proposal_id:randomUUID(),board_id:randomUUID(),owner_user_id:randomUUID(),client_request_id:randomUUID(),approval_id:randomUUID(),expected_revision_id:randomUUID(),payload_sha256:"a".repeat(64)};
  assert.deepEqual(decodeEditRecovery(JSON.stringify(value),value.owner_user_id,value.board_id),value);
  const result={...value,base_revision_id:value.expected_revision_id} as unknown as EditTransaction;
  assertEditCommitResult(result,value);
  for(const field of ["proposal_id","board_id","client_request_id","approval_id","base_revision_id","payload_sha256"] as const)assert.throws(()=>assertEditCommitResult({...result,[field]:"different"},value));
  for(const changed of [{...value,approval_token:"secret"},{...value,owner_user_id:randomUUID()},{...value,board_id:randomUUID()},{...value,client_request_id:"bad"},{...value,payload_sha256:"bad"}])assert.throws(()=>decodeEditRecovery(JSON.stringify(changed),value.owner_user_id,value.board_id));
  assert.equal(decodeEditRecovery(null,value.owner_user_id,value.board_id),null);
  assert.throws(()=>decodeEditRecovery("bad JSON",value.owner_user_id,value.board_id));
});

test("preview verification rejects corrupt bytes, tenant/revision substitution and check misbinding",async()=>{
  const board=randomUUID(),owner=randomUUID(),project=randomUUID(),base=randomUUID(),proposal=randomUUID();
  const report={board_id:board,revision:1,violations:[]};
  const value={schema:"edit_proposal/1",proposal_id:proposal,owner_user_id:owner,project_id:project,board_id:board,base_revision_id:base,base_revision:1,
    request_sha256:"1".repeat(64),base_sha256:"2".repeat(64),preview_sha256:"3".repeat(64),checks_sha256:"4".repeat(64),
    intent:{rationale:"Explicit QA",expected_benefit:"None established",risks:[]},prepared_operations:[{}],changes:[{path:["constraints"],fields:[],kind:"changed"}],
    preview:{id:board,revision:1,schema_version:1,outline:{vertices:[{x:0,y:0},{x:100,y:0},{x:0,y:100}]},layers:[],components:[],terminals:[],nets:[],traces:[],vias:[],component_definitions:[],footprint_definitions:[]},
    checks:{phase:"preview",post_commit:"not_run",engine_sha256:"5".repeat(64),rules:[],not_run:[],baseline:report,proposed:report}} as unknown as EditArtifact;
  const bytes=new TextEncoder().encode(JSON.stringify(value));
  const receipt={proposal_id:proposal,project_id:project,board_id:board,base_revision_id:base,base_revision:1,request_sha256:value.request_sha256,base_sha256:value.base_sha256,
    preview_sha256:value.preview_sha256,payload_sha256:await editDigest(bytes),payload_bytes:bytes.length,change_count:1,operation_count:1,transaction_kind:"edit",source_transaction_id:null} as EditReceipt;
  assert.deepEqual(await verifyEditArtifact(bytes,receipt,owner),value);
  await assert.rejects(verifyEditArtifact(bytes,{...receipt,payload_sha256:"0".repeat(64)},owner));
  await assert.rejects(verifyEditArtifact(bytes,{...receipt,payload_bytes:bytes.length+1},owner));
  await assert.rejects(verifyEditArtifact(bytes,receipt,randomUUID()));
  await assert.rejects(verifyEditArtifact(bytes,{...receipt,base_revision_id:randomUUID()},owner));
  for(const malformed of [{...value,checks:{...value.checks,proposed:{...report,revision:2}}},{...value,preview:{...value.preview,id:randomUUID()}},{...value,source_transaction_id:randomUUID()}]) {
    const raw=new TextEncoder().encode(JSON.stringify(malformed));
    await assert.rejects(verifyEditArtifact(raw,{...receipt,payload_sha256:await editDigest(raw),payload_bytes:raw.length},owner));
  }
});

test("exact preview decoding refuses unsafe numeric snapshots without treating quoted text as a number",()=>{
  assert.throws(()=>parseEditJson('{"position":{"x":9007199254740993,"y":0}}'));
  assert.throws(()=>parseEditJson('{"value":1e999}'));
  assert.deepEqual(parseEditJson('{"coordinate":9007199254740991,"text":"9007199254740993","fraction":0.25}'),{coordinate:9007199254740991,text:"9007199254740993",fraction:0.25});
});
