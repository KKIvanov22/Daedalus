"use client";

import { memo, useEffect, useRef, useState, type FormEvent } from "react";
import { editApi } from "@/lib/assistant-proposal-api";
import type { EditPostChecks, EditReceipt, EditTransaction, ProposalSpicePairs } from "@/lib/assistant-proposal-contracts";
import { clearAssistantRecovery, LEGACY_ASSISTANT_UNDO_PREFIX, readAssistantRecovery, removeAssistantRecovery, saveAssistantRecovery, type AssistantRecoveryRecord } from "@/lib/assistant-command-recovery";
import { editDigest } from "@/lib/assistant-proposal-integrity";
import { EditChecks } from "./assistant-edit-checks";
import { EditPostCommitAnalyses } from "./assistant-edit-analyses";
import { EditAnalysisPicker } from "./assistant-edit-analysis-picker";
import { EditCommittedSpice } from "./assistant-edit-spice";
import type { EditAnalysisRequest } from "@/lib/assistant-proposal-analysis-contracts";
import type { EditEditorState } from "./assistant-edit-library";

type UndoDraftInput={transaction_id:string;inverse_sha256:string;rationale:string;benefit:string;risks:string;analysis_requests:EditAnalysisRequest[]};
type UndoRequestInput={rationale:string;expected_benefit:string;risks:string[];analysis_requests?:EditAnalysisRequest[]};
type UndoRecoveryInput={transaction_id:string;inverse_sha256:string;request:UndoRequestInput};
const uuid=(value:unknown)=>typeof value==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
function validUndoDraft(value:unknown,transactionId:string,inverseSha256:string):value is UndoDraftInput {
  if(!value||typeof value!=="object"||Array.isArray(value))return false;
  const row=value as Partial<UndoDraftInput>;
  return row.transaction_id===transactionId&&row.inverse_sha256===inverseSha256&&typeof row.rationale==="string"&&row.rationale.length<=4000&&
    typeof row.benefit==="string"&&row.benefit.length<=4000&&typeof row.risks==="string"&&row.risks.length<=64016&&Array.isArray(row.analysis_requests)&&row.analysis_requests.length<=16&&
    row.analysis_requests.every(item=>Boolean(item&&["power","thermal","trace"].includes(item.analysis)&&uuid(item.scenario_id)&&Array.isArray(item.target_ids)&&item.target_ids.length<=20&&item.target_ids.every(uuid)));
}
function validUndoRequest(value:unknown):value is UndoRequestInput {
  if(!value||typeof value!=="object"||Array.isArray(value))return false;
  const row=value as Partial<UndoRequestInput>;
  return typeof row.rationale==="string"&&row.rationale.length>0&&row.rationale.length<=4000&&
    typeof row.expected_benefit==="string"&&row.expected_benefit.length>0&&row.expected_benefit.length<=4000&&Array.isArray(row.risks)&&row.risks.length<=16&&row.risks.every(item=>typeof item==="string"&&item.length<=4000)&&
    (row.analysis_requests===undefined||Array.isArray(row.analysis_requests)&&row.analysis_requests.length<=16&&row.analysis_requests.every(item=>Boolean(item&&["power","thermal","trace"].includes(item.analysis)&&uuid(item.scenario_id)&&Array.isArray(item.target_ids)&&item.target_ids.length<=20&&item.target_ids.every(uuid))));
}
function validUndoRecovery(value:unknown,transactionId:string,inverseSha256:string):value is UndoRecoveryInput {
  return Boolean(value&&typeof value==="object"&&!Array.isArray(value)&&(value as UndoRecoveryInput).transaction_id===transactionId&&
    (value as UndoRecoveryInput).inverse_sha256===inverseSha256&&validUndoRequest((value as UndoRecoveryInput).request));
}

const message=(cause:unknown)=>cause instanceof Error?cause.message:"Unable to inspect the saved transaction.";
const pause=(signal:AbortSignal)=>new Promise<void>(resolve=>{
  const done=()=>{clearTimeout(timer);signal.removeEventListener("abort",done);resolve();};
  const timer=setTimeout(done,3000);signal.addEventListener("abort",done,{once:true});if(signal.aborted)done();
});

export const EditTransactionView=memo(function EditTransactionView(props:EditEditorState&{id:string;ownerId:string;onPreview:(receipt:EditReceipt)=>void}) {
  const [tx,setTx]=useState<EditTransaction|null>(null),[checks,setChecks]=useState<EditPostChecks|null>(null),[spice,setSpice]=useState<ProposalSpicePairs|null>(null);
  const [refresh,setRefresh]=useState(0),[error,setError]=useState(""),[notice,setNotice]=useState(""),[busy,setBusy]=useState(false);
  const [rationale,setRationale]=useState(""),[benefit,setBenefit]=useState(""),[risks,setRisks]=useState(""),[fresh,setFresh]=useState(false);
  const [analysisRequests,setAnalysisRequests]=useState<EditAnalysisRequest[]>([]);
  const [undoRecoveryReady,setUndoRecoveryReady]=useState(false),[undoRecoveryError,setUndoRecoveryError]=useState("");
  const [pendingUndo,setPendingUndo]=useState<AssistantRecoveryRecord|null>(null);
  const [legacyUndo,setLegacyUndo]=useState<{digest:string;id:string}|null>(null);
  const lifetime=useRef<AbortController|null>(null);
  const undoDraftKey=`undo-draft:${props.id}`,undoRequestKey=`undo:${props.id}`;
  const undoLegacyKey=`${LEGACY_ASSISTANT_UNDO_PREFIX}${props.ownerId}:${props.boardId}`;
  const transactionId=tx?.transaction_id,transactionRevision=tx?.committed_revision,inverseSha=tx?.inverse_sha256;
  useEffect(()=>{
    const controller=new AbortController();lifetime.current=controller;
    void(async()=>{
      try {
        do {
          const value=await editApi.transaction(props.id,controller.signal);
          if(controller.signal.aborted)return;
          if(value.transaction_id!==props.id||value.board_id!==props.boardId)throw new Error("Transaction scope differs from this board.");
          setTx(value);setError("");
          if(value.post_checks.status==="completed") {const result=await editApi.checks(value,controller.signal);if(!controller.signal.aborted)setChecks(result);}
          const comparisons=await editApi.transactionSpice(value.transaction_id,controller.signal);
          if(controller.signal.aborted)return;
          if(comparisons.schema!=="proposal_spice_pairs/1"||comparisons.proposal_id!==value.proposal_id||comparisons.payload_sha256!==value.payload_sha256||!Array.isArray(comparisons.pairs)||comparisons.pairs.length>8||comparisons.pairs.some(pair=>pair.proposal_id!==value.proposal_id||pair.payload_sha256!==value.payload_sha256||pair.post_commit_evidence&&pair.post_commit_evidence.transaction_id!==value.transaction_id))throw new Error("Saved SPICE evidence does not match this transaction and its approved audit.");
          setSpice(comparisons);
          const spicePending=comparisons.pairs.some(pair=>!pair.post_commit||pair.post_commit.status==="pending"||pair.post_commit.status==="running");
          if((value.post_checks.status==="completed"||value.post_checks.status==="failed")&&!spicePending)return;
          await pause(controller.signal);
        } while(!controller.signal.aborted);
      } catch(cause){if(!controller.signal.aborted)setError(message(cause));}
    })();return()=>{controller.abort();lifetime.current=null;};
  },[props.id,props.boardId,refresh]);

  useEffect(()=>{
    if(!transactionId||transactionRevision===undefined||!inverseSha)return;
    setUndoRecoveryReady(false);
    try {
      const records=readAssistantRecovery(sessionStorage,props.ownerId,props.boardId);
      const pending=records.find(row=>row.kind==="proposal_command"&&row.key===undoRequestKey)??null;
      const draft=records.find(row=>row.kind==="proposal_command"&&row.key===undoDraftKey)??null;
      if(pending){
        if(!pending.request_id||pending.revision!==transactionRevision||!validUndoRecovery(pending.input,transactionId,inverseSha))throw new Error("Saved undo recovery does not match this transaction. Remove it before continuing.");
        const request=pending.input.request;
        setPendingUndo(pending);setRationale(request.rationale);setBenefit(request.expected_benefit);setRisks(request.risks.join("\n"));setAnalysisRequests(request.analysis_requests??[]);
      }else if(draft){
        if(draft.request_id!==null||draft.revision!==transactionRevision||!validUndoDraft(draft.input,transactionId,inverseSha))throw new Error("Saved undo draft does not match this transaction. Remove it before continuing.");
        setRationale(draft.input.rationale);setBenefit(draft.input.benefit);setRisks(draft.input.risks);setAnalysisRequests(draft.input.analysis_requests);
      }
      const previousText=sessionStorage.getItem(undoLegacyKey);
      if(previousText){
        const previous=JSON.parse(previousText) as {source?:unknown;digest?:unknown;id?:unknown};
        if(previous.source===transactionId){
          if(typeof previous.digest!=="string"||!/^[a-f0-9]{64}$/.test(previous.digest)||!uuid(previous.id))throw new Error("Older undo recovery is invalid. Remove saved recovery before continuing.");
          setLegacyUndo({digest:previous.digest,id:previous.id as string});
        }
      }
    }catch(cause){setUndoRecoveryError(message(cause));}
    finally{setUndoRecoveryReady(true);}
  },[props.ownerId,props.boardId,props.id,transactionId,inverseSha,transactionRevision,undoDraftKey,undoRequestKey,undoLegacyKey]);

  useEffect(()=>{
    if(!transactionId||transactionRevision===undefined||!inverseSha||!undoRecoveryReady||undoRecoveryError||pendingUndo)return;
    const changed=Boolean(rationale||benefit||risks||analysisRequests.length);
    const timer=window.setTimeout(()=>{
      try{
        if(!changed)removeAssistantRecovery(sessionStorage,props.ownerId,props.boardId,"proposal_command",undoDraftKey);
        else saveAssistantRecovery(sessionStorage,props.ownerId,props.boardId,{kind:"proposal_command",key:undoDraftKey,request_id:null,revision:transactionRevision,
          input:{transaction_id:transactionId,inverse_sha256:inverseSha,rationale,benefit,risks,analysis_requests:analysisRequests}});
      }catch(cause){setUndoRecoveryError(message(cause));}
    },200);
    return()=>window.clearTimeout(timer);
  },[transactionId,inverseSha,transactionRevision,undoRecoveryReady,undoRecoveryError,pendingUndo,rationale,benefit,risks,analysisRequests,props.ownerId,props.boardId,undoDraftKey]);
  async function audit() {
    const signal=lifetime.current?.signal;if(!tx||!signal||busy)return;
    setBusy(true);setError("");
    try {
      const raw=await editApi.audit(tx,signal);if(signal.aborted)return;
      const url=URL.createObjectURL(new Blob([raw.bytes],{type:"application/json"})),link=document.createElement("a");
      link.href=url;link.download=`edit-audit-${tx.transaction_id}.json`;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);setNotice("Audit downloaded. Its SHA-256 matches the saved transaction.");
    } catch(cause){if(!signal.aborted)setError(message(cause));}
    finally{if(!signal.aborted)setBusy(false);}
  }
  async function resolveUndo(record:AssistantRecoveryRecord,input:UndoRequestInput) {
    const signal=lifetime.current?.signal;
    if(!tx||!signal||!record.request_id||busy)return;
    setBusy(true);setError("");setNotice("");
    try {
      const receipt=await editApi.undo(tx,record.request_id,input,signal);if(signal.aborted)return;
      if(receipt.board_id!==tx.board_id||receipt.source_transaction_id!==tx.transaction_id||receipt.transaction_kind!=="undo"||record.revision!==tx.committed_revision||receipt.base_revision_id!==tx.committed_revision_id)throw new Error("Undo preview differs from the saved request and source transaction.");
      removeAssistantRecovery(sessionStorage,props.ownerId,props.boardId,"proposal_command",undoRequestKey);
      removeAssistantRecovery(sessionStorage,props.ownerId,props.boardId,"proposal_command",undoDraftKey);setPendingUndo(null);
      if(receipt.status!=="draft"||Date.parse(receipt.expires_at)<=Date.now()){setFresh(true);setNotice(`The recovered undo preview is ${receipt.status}. Create a fresh preview to inspect the current source.`);return;}
      setRationale("");setBenefit("");setRisks("");setAnalysisRequests([]);
      props.onPreview(receipt);
    }catch(cause){if(!signal.aborted)setError(message(cause));}
    finally{if(!signal.aborted)setBusy(false);}
  }
  async function retryUndo() {
    if(!tx||!pendingUndo||pendingUndo.kind!=="proposal_command"||!pendingUndo.request_id||pendingUndo.revision===null||busy||undoRecoveryError)return;
    if(!validUndoRecovery(pendingUndo.input,tx.transaction_id,tx.inverse_sha256)){setUndoRecoveryError("Saved undo request is incomplete or belongs to another transaction. Remove it before continuing.");return;}
    await resolveUndo(pendingUndo,pendingUndo.input.request);
  }
  async function undo(event?:FormEvent) {
    event?.preventDefault();
    if(!tx||busy||pendingUndo||!undoRecoveryReady||undoRecoveryError||!tx.is_current||props.revisionId!==tx.committed_revision_id||props.dirty||props.saving||props.disabled)return;
    try {
      const input:UndoRequestInput={rationale:rationale.trim().normalize("NFC"),expected_benefit:benefit.trim().normalize("NFC"),risks:risks.split(/\r?\n/).map(value=>value.trim().normalize("NFC")).filter(Boolean),...(analysisRequests.length?{analysis_requests:analysisRequests}:{})};
      if(!input.rationale||!input.expected_benefit||input.risks.length>16||input.risks.some(value=>value.length>4000))throw new Error("Supply a rationale, expected benefit and at most 16 risk lines of 4000 characters or fewer.");
      const digest=await editDigest(new TextEncoder().encode(JSON.stringify(input)));
      if(legacyUndo&&legacyUndo.digest!==digest)throw new Error("An earlier undo request may already have reached the server. Re-enter its exact inputs or explicitly forget its identity before creating another request.");
      const record=saveAssistantRecovery(sessionStorage,props.ownerId,props.boardId,{kind:"proposal_command",key:undoRequestKey,request_id:legacyUndo?.id??crypto.randomUUID(),revision:tx.committed_revision,input:{transaction_id:tx.transaction_id,inverse_sha256:tx.inverse_sha256,request:input}});
      const pending=record.find(row=>row.kind==="proposal_command"&&row.key===undoRequestKey);
      if(!pending)throw new Error("Unable to save undo request recovery.");
      setPendingUndo(pending);removeAssistantRecovery(sessionStorage,props.ownerId,props.boardId,"proposal_command",undoDraftKey);
      if(legacyUndo){sessionStorage.removeItem(undoLegacyKey);setLegacyUndo(null);}
      await resolveUndo(pending,input);
    }catch(cause){setError(message(cause));}
  }
  const canUndo=tx?.is_current&&props.revisionId===tx.committed_revision_id&&!props.dirty&&!props.saving&&!props.disabled;
  return <section aria-label="Committed assistant transaction" className="pcb-edit-transaction">
    <h4>Committed transaction</h4>{error?<p role="alert" className="pcb-assistant-error">{error}</p>:null}{notice?<p role="status">{notice}</p>:null}
    {!undoRecoveryReady?<p role="status">Checking saved undo requests…</p>:null}
    {undoRecoveryError?<div role="alert" className="pcb-assistant-notice"><p className="pcb-assistant-error">{undoRecoveryError}</p><button type="button" className="pcb-tool" onClick={()=>{if(!window.confirm("Remove all saved assistant requests for this board? Any unresolved request will need to be recovered from server history."))return;try{clearAssistantRecovery(sessionStorage,props.ownerId,props.boardId);setPendingUndo(null);setUndoRecoveryError("");}catch(cause){setUndoRecoveryError(message(cause));}}}>Remove saved recovery for this board</button></div>:null}
    {pendingUndo?<section aria-label="Unconfirmed undo request" className="pcb-assistant-notice"><h5>Recover an undo request</h5><p>This exact undo request may already have created a preview. Retry its saved identity to recover that preview without creating another.</p><p>Source transaction {props.id} · request {pendingUndo.request_id}</p><button type="button" className="pcb-tool" disabled={busy||Boolean(undoRecoveryError)} onClick={()=>void retryUndo()}>{busy?"Checking saved undo…":"Retry saved undo"}</button><button type="button" className="pcb-tool" disabled={busy} onClick={()=>{if(!window.confirm("Forget this undo request identity? If the server accepted it, an undo preview may already exist in proposal history."))return;try{removeAssistantRecovery(sessionStorage,props.ownerId,props.boardId,"proposal_command",undoRequestKey);setPendingUndo(null);setError("");}catch(cause){setUndoRecoveryError(message(cause));}}}>Forget unresolved undo identity</button></section>:null}
    {legacyUndo?<section aria-label="Older undo request identity" className="pcb-assistant-notice"><h5>Recover an earlier undo request</h5><p>An earlier editor saved only this request’s fingerprint, so re-enter the exact rationale, expected benefit, risks and calculation selections. Submitting the same inputs will reuse its original identity.</p><button type="button" className="pcb-tool" onClick={()=>{if(!window.confirm("Forget the older undo request identity? If the server accepted it, an undo preview may already exist in proposal history."))return;try{sessionStorage.removeItem(undoLegacyKey);setLegacyUndo(null);}catch(cause){setUndoRecoveryError(message(cause));}}}>Forget earlier undo identity</button></section>:null}
    <button type="button" className="pcb-tool" onClick={()=>setRefresh(value=>value+1)}>Refresh transaction</button>
    {!tx?<p role="status">Loading transaction…</p>:<>
      <dl className="pcb-document-facts"><dt>Transaction</dt><dd>{tx.transaction_id}</dd><dt>Saved revision</dt><dd>{tx.committed_revision} · {tx.committed_revision_id}</dd><dt>Type</dt><dd>{tx.transaction_kind}</dd>{tx.source_transaction_id?<><dt>Reverses transaction</dt><dd>{tx.source_transaction_id}</dd></>:null}<dt>Current board head</dt><dd>{tx.is_current?"Yes":"No — a later revision exists"}</dd><dt>Post-commit checks</dt><dd>{tx.post_checks.status} · {tx.post_checks.attempts} attempts{tx.post_checks.error_code?` · ${tx.post_checks.error_code}`:""}</dd></dl>
      {tx.post_checks.status==="failed"?<p className="pcb-assistant-error">Post-commit checks failed to complete. This transaction has no completed post-check result. The committed revision remains in history.</p>:null}
      {checks?<details open><summary>Actual checks on committed revision {tx.committed_revision}</summary><EditChecks report={checks.report} label="Post-commit checks"/>{checks.bound_analyses?.length?<EditPostCommitAnalyses analyses={checks.bound_analyses}/>:null}<p>Validation engine SHA-256: {checks.engine_sha256}</p><ul>{checks.not_run.map(item=><li key={item.analysis}>{item.analysis} not run: {item.reason}</li>)}</ul></details>:null}
      {spice?<EditCommittedSpice pairs={spice.pairs}/>:null}
      <button type="button" className="pcb-tool" disabled={busy} onClick={()=>void audit()}>Download transaction audit</button>
      <details><summary>Review an undo</summary><p>Undo restores this transaction’s exact preimage in a new revision. It requires its own inspected preview and explicit approval. Any later saved edit prevents this undo.</p>
        {!canUndo?<p className="pcb-assistant-notice">Undo is available only at this exact committed revision with a clean editor. Refresh or resolve local edits first. A later revision cannot be silently rebased.</p>:null}
        <form aria-label="Create an undo preview" onSubmit={event=>void undo(event)}><fieldset disabled={busy||!canUndo||!undoRecoveryReady||Boolean(undoRecoveryError)||Boolean(pendingUndo)}><legend>Undo intent</legend>
          <p>Unsubmitted undo details stay in this browser tab for up to seven days. A request that may have reached the server is kept with its exact input for explicit retry.</p>
          <label className="field">Undo rationale<textarea value={rationale} maxLength={4000} required onChange={event=>setRationale(event.target.value)}/></label>
          <label className="field">Expected benefit of undo<textarea value={benefit} maxLength={4000} required onChange={event=>setBenefit(event.target.value)}/></label>
          <label className="field">Undo risks, one per line<textarea value={risks} maxLength={64016} onChange={event=>setRisks(event.target.value)}/></label>
          <EditAnalysisPicker boardId={props.boardId} revision={props.revision} disabled={busy||!canUndo} value={analysisRequests} onChange={setAnalysisRequests}/>
          <button type="submit" className="pcb-tool">{legacyUndo?"Retry previous undo request":"Create undo preview"}</button>{fresh&&!legacyUndo?<button type="button" className="pcb-tool" onClick={()=>void undo()}>Create fresh undo preview</button>:null}
          {(rationale||benefit||risks||analysisRequests.length)?<button type="button" className="pcb-tool" onClick={()=>{if(!window.confirm("Discard this unpublished undo request draft from this tab?"))return;try{removeAssistantRecovery(sessionStorage,props.ownerId,props.boardId,"proposal_command",undoDraftKey);setRationale("");setBenefit("");setRisks("");setAnalysisRequests([]);setError("");}catch(cause){setUndoRecoveryError(message(cause));}}}>Discard undo draft</button>:null}
        </fieldset></form>
      </details>
    </>}
  </section>;
});
