"use client";

import { memo, useEffect, useRef, useState, type FormEvent } from "react";
import { editApi } from "@/lib/assistant-proposal-api";
import { editDigest } from "@/lib/assistant-proposal-integrity";
import type { EditPostChecks, EditReceipt, EditTransaction, ProposalSpicePairs } from "@/lib/assistant-proposal-contracts";
import { EditChecks } from "./assistant-edit-checks";
import { EditPostCommitAnalyses } from "./assistant-edit-analyses";
import { EditAnalysisPicker } from "./assistant-edit-analysis-picker";
import { EditCommittedSpice } from "./assistant-edit-spice";
import type { EditAnalysisRequest } from "@/lib/assistant-proposal-analysis-contracts";
import type { EditEditorState } from "./assistant-edit-library";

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
  const lifetime=useRef<AbortController|null>(null);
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
  async function undo(event?:FormEvent,forceFresh=false) {
    event?.preventDefault();const signal=lifetime.current?.signal;
    if(!tx||!signal||busy||!tx.is_current||props.revisionId!==tx.committed_revision_id||props.dirty||props.saving||props.disabled)return;
    setBusy(true);setError("");setNotice("");
    try {
      const input={rationale:rationale.trim().normalize("NFC"),expected_benefit:benefit.trim().normalize("NFC"),risks:risks.split(/\r?\n/).map(value=>value.trim().normalize("NFC")).filter(Boolean),...(analysisRequests.length?{analysis_requests:analysisRequests}:{})};
      if(!input.rationale||!input.expected_benefit||input.risks.length>16)throw new Error("Supply a rationale, expected benefit and at most 16 risk lines.");
      const digest=await editDigest(new TextEncoder().encode(JSON.stringify(input)));
      signal.throwIfAborted();
      const key=`pcb-assistant-undo-request-v1:${props.ownerId}:${props.boardId}`;
      const stored=sessionStorage.getItem(key),previous=stored?JSON.parse(stored) as {source:string;digest:string;id:string}:null;
      const id=!forceFresh&&previous?.source===tx.transaction_id&&previous.digest===digest&&/^[0-9a-f-]{36}$/i.test(previous.id)?previous.id:crypto.randomUUID();
      sessionStorage.setItem(key,JSON.stringify({source:tx.transaction_id,digest,id}));
      const receipt=await editApi.undo(tx,id,input,signal);if(signal.aborted)return;
      if(receipt.board_id!==tx.board_id||receipt.source_transaction_id!==tx.transaction_id||receipt.transaction_kind!=="undo")throw new Error("Undo preview differs from the selected source transaction.");
      if(receipt.status!=="draft"||Date.parse(receipt.expires_at)<=Date.now()){setFresh(true);setNotice(`The previous undo preview is ${receipt.status}. Create a fresh preview to inspect the current source.`);return;}
      props.onPreview(receipt);
    } catch(cause){if(!signal.aborted)setError(message(cause));}
    finally{if(!signal.aborted)setBusy(false);}
  }
  const canUndo=tx?.is_current&&props.revisionId===tx.committed_revision_id&&!props.dirty&&!props.saving&&!props.disabled;
  return <section aria-label="Committed assistant transaction" className="pcb-edit-transaction">
    <h4>Committed transaction</h4>{error?<p role="alert" className="pcb-assistant-error">{error}</p>:null}{notice?<p role="status">{notice}</p>:null}
    <button type="button" className="pcb-tool" onClick={()=>setRefresh(value=>value+1)}>Refresh transaction</button>
    {!tx?<p role="status">Loading transaction…</p>:<>
      <dl className="pcb-document-facts"><dt>Transaction</dt><dd>{tx.transaction_id}</dd><dt>Saved revision</dt><dd>{tx.committed_revision} · {tx.committed_revision_id}</dd><dt>Type</dt><dd>{tx.transaction_kind}</dd>{tx.source_transaction_id?<><dt>Reverses transaction</dt><dd>{tx.source_transaction_id}</dd></>:null}<dt>Current board head</dt><dd>{tx.is_current?"Yes":"No — a later revision exists"}</dd><dt>Post-commit checks</dt><dd>{tx.post_checks.status} · {tx.post_checks.attempts} attempts{tx.post_checks.error_code?` · ${tx.post_checks.error_code}`:""}</dd></dl>
      {tx.post_checks.status==="failed"?<p className="pcb-assistant-error">Post-commit checks failed to complete. This transaction has no completed post-check result. The committed revision remains in history.</p>:null}
      {checks?<details open><summary>Actual checks on committed revision {tx.committed_revision}</summary><EditChecks report={checks.report} label="Post-commit checks"/>{checks.bound_analyses?.length?<EditPostCommitAnalyses analyses={checks.bound_analyses}/>:null}<p>Validation engine SHA-256: {checks.engine_sha256}</p><ul>{checks.not_run.map(item=><li key={item.analysis}>{item.analysis} not run: {item.reason}</li>)}</ul></details>:null}
      {spice?<EditCommittedSpice pairs={spice.pairs}/>:null}
      <button type="button" className="pcb-tool" disabled={busy} onClick={()=>void audit()}>Download transaction audit</button>
      <details><summary>Review an undo</summary><p>Undo restores this transaction’s exact preimage in a new revision. It requires its own inspected preview and explicit approval. Any later saved edit prevents this undo.</p>
        {!canUndo?<p className="pcb-assistant-notice">Undo is available only at this exact committed revision with a clean editor. Refresh or resolve local edits first. A later revision cannot be silently rebased.</p>:null}
        <form aria-label="Create an undo preview" onSubmit={event=>void undo(event)}><fieldset disabled={busy||!canUndo}><legend>Undo intent</legend>
          <label className="field">Undo rationale<textarea value={rationale} maxLength={4000} required onChange={event=>setRationale(event.target.value)}/></label>
          <label className="field">Expected benefit of undo<textarea value={benefit} maxLength={4000} required onChange={event=>setBenefit(event.target.value)}/></label>
          <label className="field">Undo risks, one per line<textarea value={risks} maxLength={64016} onChange={event=>setRisks(event.target.value)}/></label>
          <EditAnalysisPicker boardId={props.boardId} revision={props.revision} disabled={busy||!canUndo} value={analysisRequests} onChange={setAnalysisRequests}/>
          <button type="submit" className="pcb-tool">Create undo preview</button>{fresh?<button type="button" className="pcb-tool" onClick={()=>void undo(undefined,true)}>Create fresh undo preview</button>:null}
        </fieldset></form>
      </details>
    </>}
  </section>;
});
