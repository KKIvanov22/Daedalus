import { assistantRequest as request } from "./assistant-request";
import { browserSessionFetch } from "./session-coordinator";
import { ClientApiError } from "./client-api";
import type { CanonicalBoard } from "./contracts";
import type { EditApproval, EditCommitIdentity, EditPage, EditPostChecks, EditReceipt, EditTransaction, ProposalSpicePair, ProposalSpicePairs } from "./assistant-proposal-contracts";
import { assertEditBoard, editDigest, verifyEditArtifact, parseEditJson } from "./assistant-proposal-integrity";
import { assertPostCommitAnalyses } from "./assistant-proposal-analysis-integrity";
import type { EditAnalysisRequest } from "./assistant-proposal-analysis-contracts";
import type { AnalysisRun } from "./assistant-analysis-contracts";

async function jsonArtifact(path:string,sha:string,signal:AbortSignal,size?:number,maxBytes=16*1024**2) {
  if(!/^[a-f0-9]{64}$/.test(sha)||size!==undefined&&(!Number.isSafeInteger(size)||size<1||size>maxBytes))throw new Error("Invalid saved artifact metadata.");
  const combined=AbortSignal.any([signal,AbortSignal.timeout(60_000)]);
  const response=await browserSessionFetch(`/api/assistant${path}`,{signal:combined});
  if(!response.ok){const error=await response.json();throw new ClientApiError(error.error??"Unable to load this saved artifact.",response.status);}
  const reader=response.body?.getReader();if(!reader)throw new Error("The artifact response was empty.");
  const chunks:Uint8Array[]=[],limit=size??maxBytes;let length=0;
  try {
    if(response.headers.get("content-type")?.split(";",1)[0]!=="application/json"||response.headers.get("etag")!==`"${sha}"`)throw new Error("The artifact response does not match its saved fingerprint.");
    while(true){const {done,value}=await reader.read();if(done)break;length+=value.length;if(length>limit)throw new Error("The artifact exceeds its saved byte budget.");chunks.push(value);}
    if(size!==undefined&&length!==size)throw new Error("The artifact does not match its saved byte count.");
    const bytes=new Uint8Array(length);let offset=0;for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.length;}
    if(await editDigest(bytes)!==sha)throw new Error("The artifact failed its saved SHA-256 check.");
    combined.throwIfAborted();return {bytes,text:new TextDecoder("utf-8",{fatal:true}).decode(bytes)};
  } finally {await reader.cancel().catch(()=>undefined);reader.releaseLock();}
}

export const editApi={
  history:(boardId:string,before:string|undefined,signal:AbortSignal)=>request<{board_id:string;transactions:EditTransaction[];next_cursor:string|null}>(`/boards/${boardId}/transactions?${new URLSearchParams({limit:"10",...(before?{before}:{})})}`,undefined,signal),
  list:(boardId:string,before:string|undefined,signal:AbortSignal)=>request<EditPage>(`/boards/${boardId}/proposals?${new URLSearchParams({limit:"10",...(before?{before}:{})})}`,undefined,signal),
  receipt:(id:string,signal:AbortSignal)=>request<EditReceipt>(`/proposals/${id}`,undefined,signal),
  change:(id:string,index:number,signal:AbortSignal)=>request<{payload_sha256:string;index:number;before:unknown;after:unknown}>(`/proposals/${id}/changes/${index}`,undefined,signal),
  inspect:async(receipt:EditReceipt,ownerId:string,signal:AbortSignal)=>{
    const [raw,base]=await Promise.all([jsonArtifact(`/proposals/${receipt.proposal_id}/artifact`,receipt.payload_sha256,signal,receipt.payload_bytes),jsonArtifact(`/proposals/${receipt.proposal_id}/base`,receipt.base_sha256,signal,undefined,64*1024**2)]);
    const artifact=await verifyEditArtifact(raw.bytes,receipt,ownerId),before=parseEditJson(base.text) as CanonicalBoard;
    assertEditBoard(before,receipt.board_id,receipt.base_revision);signal.throwIfAborted();return {artifact,before};
  },
  approve:(receipt:EditReceipt,requestId:string,checks:string,signal:AbortSignal,analysisAcknowledgements:string[]=[],spiceAcknowledgements:string[]=[])=>request<EditApproval>(`/proposals/${receipt.proposal_id}/approve`,{client_request_id:requestId,expected_revision_id:receipt.base_revision_id,payload_sha256:receipt.payload_sha256,checks_sha256:checks,acknowledge_risks:true,analysis_acknowledgements:analysisAcknowledgements,spice_acknowledgements:spiceAcknowledgements},signal),
  spicePairs:(proposalId:string,signal:AbortSignal)=>request<ProposalSpicePairs>(`/proposals/${proposalId}/spice`,undefined,signal),
  runSpice:(receipt:EditReceipt,scenarioId:string,run:AnalysisRun,requestId:string,signal:AbortSignal)=>request<ProposalSpicePair>(`/proposals/${receipt.proposal_id}/spice`,{client_request_id:requestId,expected_revision_id:receipt.base_revision_id,payload_sha256:receipt.payload_sha256,scenario_id:scenarioId,run},signal),
  cancelSpice:(proposalId:string,pairId:string,signal:AbortSignal)=>request<ProposalSpicePair>(`/proposals/${proposalId}/spice/${pairId}/cancel`,{},signal),
  transactionSpice:(transactionId:string,signal:AbortSignal)=>request<ProposalSpicePairs>(`/transactions/${transactionId}/spice`,undefined,signal),
  commit:(identity:EditCommitIdentity,token:string|null,signal:AbortSignal)=>request<EditTransaction>(`/proposals/${identity.proposal_id}/commit`,{client_request_id:identity.client_request_id,approval_id:identity.approval_id,expected_revision_id:identity.expected_revision_id,payload_sha256:identity.payload_sha256,approval_token:token},signal),
  revoke:(receipt:Pick<EditReceipt,"proposal_id"|"payload_sha256">,signal:AbortSignal)=>request<{revoked:number}>(`/proposals/${receipt.proposal_id}/revoke-approval`,{payload_sha256:receipt.payload_sha256},signal),
  dismiss:(receipt:EditReceipt,signal:AbortSignal)=>request<EditReceipt>(`/proposals/${receipt.proposal_id}/dismiss`,{payload_sha256:receipt.payload_sha256},signal),
  transaction:(id:string,signal:AbortSignal)=>request<EditTransaction>(`/transactions/${id}`,undefined,signal),
  undo:(transaction:EditTransaction,requestId:string,input:{rationale:string;expected_benefit:string;risks:string[];analysis_requests?:EditAnalysisRequest[]},signal:AbortSignal)=>request<EditReceipt>(`/transactions/${transaction.transaction_id}/undo-proposals`,{client_request_id:requestId,expected_revision_id:transaction.committed_revision_id,inverse_sha256:transaction.inverse_sha256,...input},signal),
  audit:async(tx:EditTransaction,signal:AbortSignal)=>jsonArtifact(`/transactions/${tx.transaction_id}/audit`,tx.audit_sha256,signal),
  checks:async(tx:EditTransaction,signal:AbortSignal)=>{
    if(tx.post_checks.status!=="completed"||!tx.post_checks.result_sha256)throw new Error("Post-commit checks are not completed.");
    const raw=await jsonArtifact(`/transactions/${tx.transaction_id}/post-checks`,tx.post_checks.result_sha256,signal);
    const result=parseEditJson(raw.text) as EditPostChecks;
    if(result.schema!=="edit_post_checks/1"||result.phase!=="post_commit"||result.transaction_id!==tx.transaction_id||result.revision_id!==tx.committed_revision_id||result.board_id!==tx.board_id||result.board_sha256!==tx.committed_sha256||result.report?.revision!==tx.committed_revision||!Array.isArray(result.report.violations))throw new Error("Post-check evidence does not match this saved transaction.");
    assertPostCommitAnalyses(result.bound_analyses,{boardId:tx.board_id,revision:tx.committed_revision,hash:tx.committed_sha256});
    return result;
  },
};
