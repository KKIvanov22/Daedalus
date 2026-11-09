import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import test from "node:test";
import {verifyCatalogSubmission} from "./assistant-catalog-submission-integrity.ts";
import type {CatalogSubmission} from "./assistant-catalog-contracts.ts";

const sample=():CatalogSubmission=>{
  const input={kind:"withdrawal" as const,part_id:"part",body:{client_request_id:"request",expected_revision_id:"revision",reason:"Unicode α 😀\n\nexact note"}};
  return {schema:"catalog_submission/1",board_id:"board",project_id:"project",client_request_id:"request",payload_sha256:createHash("sha256").update(JSON.stringify(input)).digest("hex"),created_at:new Date().toISOString(),expires_at:new Date().toISOString(),kind:"withdrawal",status:"unconfirmed",identity:null,part_id:"part",result:null,input_json:JSON.stringify(input)};
};
test("exact Unicode recovery input verifies and changed delivered input fails",async()=>{
  const value=sample();await verifyCatalogSubmission(value,"board","request");
  value.client_request_id="other";await assert.rejects(verifyCatalogSubmission(value,"board","request"),/does not match/);
  const corrupt=sample();corrupt.input_json=corrupt.input_json!.replace("Unicode","Changed");
  await assert.rejects(verifyCatalogSubmission(corrupt,"board","request"),/hash check/);
});
test("wrong board, omitted body, result state and over-budget recovery fail closed",async()=>{
  await assert.rejects(verifyCatalogSubmission(sample(),"foreign","request"));
  const missing=sample();delete missing.input_json;await assert.rejects(verifyCatalogSubmission(missing,"board","request"));
  const state=sample();state.status="recorded";await assert.rejects(verifyCatalogSubmission(state,"board","request"),/recovery state/);
  const large=sample();large.input_json="x".repeat(128*1024+1);await assert.rejects(verifyCatalogSubmission(large,"board","request"),/byte budget/);
});
