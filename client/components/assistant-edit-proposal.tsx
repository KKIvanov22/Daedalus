"use client";

import { memo, useCallback, useEffect, useRef, useState } from "react";
import type { CanonicalBoard } from "@/lib/contracts";
import { editApi } from "@/lib/assistant-proposal-api";
import { assertEditSource } from "@/lib/assistant-proposal-integrity";
import { clearAssistantRecovery, removeAssistantRecovery, readAssistantRecovery, saveAssistantRecovery, type AssistantRecoveryRecord } from "@/lib/assistant-command-recovery";
import { EDIT_PROPOSAL_RISK_ACKNOWLEDGEMENT } from "@/lib/assistant-proposal-contracts";
import type { EditApproval, EditArtifact, EditChange, EditCommitIdentity, EditReceipt } from "@/lib/assistant-proposal-contracts";
import { EditComparison } from "./assistant-edit-comparison";
import { EditChecks } from "./assistant-edit-checks";
import { EditPreviewAnalyses } from "./assistant-edit-analyses";
import { EditTransactionView } from "./assistant-edit-transaction";
import { EditProposalSpice } from "./assistant-edit-spice";
import type { EditEditorState } from "./assistant-edit-library";

const message=(cause:unknown)=>cause instanceof Error?cause.message:"Unable to inspect this proposal.";
type Props=EditEditorState&{id:string;ownerId:string;recovery:EditCommitIdentity|null;recoveryBlocked:boolean;commitAttempt:(value:EditCommitIdentity,token:string)=>Promise<void>;onChanged:(receipt?:EditReceipt)=>void};

export function EditProposalDetail(props:Props) {
  const [receipt,setReceipt]=useState<EditReceipt|null>(null),[snapshot,setSnapshot]=useState<{artifact:EditArtifact;before:CanonicalBoard}|null>(null);
  const [error,setError]=useState(""),[readError,setReadError]=useState(""),[busy,setBusy]=useState(false),[ack,setAck]=useState(false);
  const [grant,setGrant]=useState<EditApproval|null>(null),[now,setNow]=useState(Date.now);
  const [pendingApproval,setPendingApproval]=useState<AssistantRecoveryRecord|null>(null),[approvalRecoveryError,setApprovalRecoveryError]=useState("");
  const [analysisAcks,setAnalysisAcks]=useState<string[]>([]);
  const [spiceState,setSpiceState]=useState<{scope:string;acks:string[];readiness:{hashes:string[];pending:boolean}}>({scope:props.id,acks:[],readiness:{hashes:[],pending:true}});
  const spiceAcks=spiceState.scope===props.id?spiceState.acks:[],spiceReadiness=spiceState.scope===props.id?spiceState.readiness:{hashes:[],pending:true};
  const setSpiceAcks=useCallback((update:string[]|((value:string[])=>string[]))=>setSpiceState(current=>({scope:props.id,acks:typeof update==="function"?update(current.scope===props.id?current.acks:[]):update,readiness:current.scope===props.id?current.readiness:{hashes:[],pending:true}})),[props.id]);
  const acknowledgeAnalysis=useCallback((hash:string,checked:boolean)=>setAnalysisAcks(value=>checked?[...value.filter(item=>item!==hash),hash]:value.filter(item=>item!==hash)),[]);
  const acknowledgeSpice=useCallback((hash:string,checked:boolean)=>setSpiceAcks(value=>checked?[...value.filter(item=>item!==hash),hash]:value.filter(item=>item!==hash)),[setSpiceAcks]);
  const updateSpiceReadiness=useCallback((value:{hashes:string[];pending:boolean})=>setSpiceState(current=>({scope:props.id,acks:current.scope===props.id?current.acks:[],readiness:value})),[props.id]);
  const invalidateLocalGrant=useCallback(()=>{setGrant(null);setAck(false);setSpiceAcks([]);},[setSpiceAcks]);
  const [page,setPage]=useState(0),[selected,setSelected]=useState<number|null>(null);
  const [detail,setDetail]=useState<{index:number;before:unknown;after:unknown}|null>(null),[changeError,setChangeError]=useState("");
  const lifetime=useRef<AbortController|null>(null);
  const authority=useRef(0);
  const receiptHeading=useRef<HTMLHeadingElement>(null);
  const approvalRecoveryKey=`approval:${props.id}`;
  useEffect(()=>{
    const controller=new AbortController();lifetime.current=controller;const generation=++authority.current;
    void editApi.receipt(props.id,controller.signal).then(async value=>{
      if(controller.signal.aborted)return;
      if(value.board_id!==props.boardId)throw new Error("This proposal belongs to another board.");
      setReceipt(value);
      if(["expired","dismissed","logout","source_unavailable"].includes(value.status)||Date.parse(value.expires_at)<=Date.now())return;
      const loaded=await editApi.inspect(value,props.ownerId,controller.signal);
      if(!controller.signal.aborted&&generation===authority.current)setSnapshot(loaded);
    }).catch(cause=>{if(!controller.signal.aborted)setReadError(message(cause));});
    const timer=window.setInterval(()=>setNow(Date.now()),1000);
    return()=>{controller.abort();lifetime.current=null;window.clearInterval(timer);};
  },[props.id,props.boardId,props.ownerId]);
  useEffect(()=>{
    if(!receipt)return;
    const timer=window.setTimeout(()=>{
      try{
        const saved=readAssistantRecovery(window.sessionStorage,props.ownerId,props.boardId).find(value=>value.kind==="proposal_command"&&value.key===approvalRecoveryKey)??null;
        if(!saved){setPendingApproval(null);setApprovalRecoveryError("");return;}
        if(receipt.status!=="draft"||receipt.transaction_id){removeAssistantRecovery(window.sessionStorage,props.ownerId,props.boardId,"proposal_command",approvalRecoveryKey);setPendingApproval(null);return;}
        const input=saved.input as Record<string,unknown>,digest=/^[a-f0-9]{64}$/;
        if(!saved.request_id||!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(saved.request_id)||saved.revision!==receipt.base_revision||
          input.proposal_id!==receipt.proposal_id||input.payload_sha256!==receipt.payload_sha256||typeof input.checks_sha256!=="string"||!digest.test(input.checks_sha256)||
          !Array.isArray(input.analysis_acknowledgements)||input.analysis_acknowledgements.some(value=>typeof value!=="string"||!digest.test(value))||
          !Array.isArray(input.spice_acknowledgements)||input.spice_acknowledgements.some(value=>typeof value!=="string"||!digest.test(value)))
          throw new Error("The saved approval request does not match this proposal and revision.");
        setPendingApproval(saved);setApprovalRecoveryError("");
      }catch(cause){setPendingApproval(null);setApprovalRecoveryError(message(cause));}
    },0);
    return()=>window.clearTimeout(timer);
  },[receipt,props.ownerId,props.boardId,approvalRecoveryKey]);
  useEffect(()=>{
    if(!receipt?.source||!["draft","pending_source"].includes(receipt.status))return;
    const controller=new AbortController();let pending=false;
    async function recheck(){
      if(pending||controller.signal.aborted)return;pending=true;
      try {
        const value=await editApi.receipt(receipt!.proposal_id,controller.signal);
        if(controller.signal.aborted)return;
        if(value.board_id!==props.boardId||value.proposal_id!==receipt!.proposal_id||value.payload_sha256!==receipt!.payload_sha256)throw new Error("Source recheck belongs to another preview.");
        assertEditSource(receipt!.source,value.source);
        if(value.status!==receipt!.status){
          setGrant(null);setAck(false);setAnalysisAcks([]);setSpiceAcks([]);setReceipt(value);
          if(!["draft","pending_source","committed"].includes(value.status)){authority.current+=1;setSnapshot(null);setDetail(null);setSelected(null);}
        }
      } catch(cause){if(!controller.signal.aborted){authority.current+=1;setGrant(null);setAck(false);setAnalysisAcks([]);setSpiceAcks([]);setSnapshot(null);setReadError(message(cause));}}
      finally{pending=false;}
    }
    void recheck();const timer=window.setInterval(()=>void recheck(),2000);
    return()=>{controller.abort();window.clearInterval(timer);};
  },[receipt,props.boardId,setSpiceAcks]);
  useEffect(()=>{
    if(selected===null||!snapshot||!receipt)return;
    const controller=new AbortController();
    void editApi.change(receipt.proposal_id,selected,controller.signal).then(value=>{
      if(controller.signal.aborted)return;
      if(value.payload_sha256!==receipt.payload_sha256||value.index!==selected)throw new Error("Change inspection does not match this immutable preview.");
      setDetail(value);setChangeError("");
    }).catch(cause=>{if(!controller.signal.aborted)setChangeError(message(cause));});
    return()=>controller.abort();
  },[selected,snapshot,receipt]);
  const expired=Boolean(receipt&&Date.parse(receipt.expires_at)<=now);
  const stale=Boolean(receipt&&receipt.base_revision_id!==props.revisionId);
  const canWrite=Boolean(snapshot&&receipt?.status==="draft"&&!expired&&!stale&&!props.dirty&&!props.saving&&!props.disabled&&!props.recoveryBlocked);
  const activeGrant=grant&&Date.parse(grant.expires_at)>now?grant:null;
  const expectedAnalyses=snapshot?.artifact.checks.bound_analyses?.map(value=>value.evidence_sha256)??[];
  const expectedSpice=spiceReadiness.hashes;
  const analysesAcknowledged=expectedAnalyses.length===analysisAcks.length&&expectedAnalyses.every(value=>analysisAcks.includes(value))&&
    !spiceReadiness.pending&&expectedSpice.length===spiceAcks.length&&expectedSpice.every(value=>spiceAcks.includes(value));
  const selectedChange=selected===null?null:snapshot?.artifact.changes[selected]??null;
  const pendingApprovalInput=pendingApproval?.input as {proposal_id?:unknown;payload_sha256?:unknown;checks_sha256?:unknown;analysis_acknowledgements?:unknown;spice_acknowledgements?:unknown}|undefined;
  const sameHashes=(left:unknown,right:string[])=>Array.isArray(left)&&left.length===right.length&&left.every((value,index)=>value===right[index]);
  const approvalRetryReady=Boolean(receipt&&snapshot&&pendingApproval&&pendingApprovalInput?.proposal_id===receipt.proposal_id&&
    pendingApprovalInput.payload_sha256===receipt.payload_sha256&&pendingApprovalInput.checks_sha256===snapshot.artifact.checks_sha256&&
    sameHashes(pendingApprovalInput.analysis_acknowledgements,expectedAnalyses)&&sameHashes(pendingApprovalInput.spice_acknowledgements,expectedSpice)&&!spiceReadiness.pending);
  async function action(kind:"approve"|"commit"|"revoke"|"dismiss"|"discard-approval") {
    const signal=lifetime.current?.signal;
    if(!signal||!receipt||busy)return;
    if((kind==="approve"||kind==="commit")&&!canWrite)return;
    setBusy(true);setError("");
    try {
      if(kind==="approve") {
        if(!snapshot||props.recovery)return;
        let requestId=pendingApproval?.request_id??"",analysisRequests=expectedAnalyses,spiceRequests=expectedSpice;
        if(pendingApproval){
          if(!approvalRetryReady||!pendingApprovalInput)return;
          analysisRequests=pendingApprovalInput.analysis_acknowledgements as string[];spiceRequests=pendingApprovalInput.spice_acknowledgements as string[];
        }else{
          if(!ack||!analysesAcknowledged)return;
          requestId=crypto.randomUUID();
          const saved=saveAssistantRecovery(window.sessionStorage,props.ownerId,props.boardId,{kind:"proposal_command",key:approvalRecoveryKey,request_id:requestId,revision:receipt.base_revision,
            input:{proposal_id:receipt.proposal_id,payload_sha256:receipt.payload_sha256,checks_sha256:snapshot.artifact.checks_sha256,analysis_acknowledgements:analysisRequests,spice_acknowledgements:spiceRequests}});
          setPendingApproval(saved.find(value=>value.kind==="proposal_command"&&value.key===approvalRecoveryKey)??null);
        }
        const issued=await editApi.approve(receipt,requestId,snapshot.artifact.checks_sha256,signal,analysisRequests,spiceRequests);
        if(signal.aborted)return;
        if(issued.client_request_id!==requestId||issued.proposal_id!==receipt.proposal_id||issued.board_id!==receipt.board_id||issued.project_id!==receipt.project_id||issued.base_revision_id!==receipt.base_revision_id||issued.payload_sha256!==receipt.payload_sha256||issued.checks_sha256!==snapshot.artifact.checks_sha256)throw new Error("Approval did not match the exact inspected preview.");
        if(JSON.stringify(issued.analysis_acknowledgements??[])!==JSON.stringify(analysisRequests))throw new Error("Approval did not acknowledge the exact requested analyses.");
        if(JSON.stringify(issued.spice_acknowledgements??[])!==JSON.stringify(spiceRequests))throw new Error("Approval did not acknowledge the exact completed SPICE comparisons.");
        removeAssistantRecovery(window.sessionStorage,props.ownerId,props.boardId,"proposal_command",approvalRecoveryKey);setPendingApproval(null);setApprovalRecoveryError("");
        setAck(true);setAnalysisAcks(analysisRequests);setSpiceAcks(spiceRequests);
        setGrant(issued);
      } else if(kind==="commit") {
        if(!activeGrant||!ack||!analysesAcknowledged)return;
        const identity=props.recovery??{proposal_id:receipt.proposal_id,board_id:receipt.board_id,owner_user_id:props.ownerId,client_request_id:crypto.randomUUID(),
          approval_id:activeGrant.approval_id,expected_revision_id:receipt.base_revision_id,payload_sha256:receipt.payload_sha256};
        if(identity.proposal_id!==receipt.proposal_id||identity.approval_id!==activeGrant.approval_id)throw new Error("Resolve the earlier commit request first.");
        // The dialog owns delivery after explicit authorization. A board-head
        // event may replace this authority-sensitive view during the request.
        await props.commitAttempt(identity,activeGrant.approval_token);
      } else if(kind==="revoke") {await editApi.revoke(receipt,signal);if(!signal.aborted){removeAssistantRecovery(window.sessionStorage,props.ownerId,props.boardId,"proposal_command",approvalRecoveryKey);setPendingApproval(null);setApprovalRecoveryError("");setGrant(null);setAck(false);setAnalysisAcks([]);setSpiceAcks([]);}}
      else if(kind==="discard-approval") {await editApi.revoke(receipt,signal);if(!signal.aborted){removeAssistantRecovery(window.sessionStorage,props.ownerId,props.boardId,"proposal_command",approvalRecoveryKey);setPendingApproval(null);setApprovalRecoveryError("");setGrant(null);setAck(false);setAnalysisAcks([]);setSpiceAcks([]);}}
      else {const result=await editApi.dismiss(receipt,signal);if(!signal.aborted){removeAssistantRecovery(window.sessionStorage,props.ownerId,props.boardId,"proposal_command",approvalRecoveryKey);setPendingApproval(null);setApprovalRecoveryError("");setGrant(null);setAck(false);setAnalysisAcks([]);setSpiceAcks([]);setReceipt(result);setSnapshot(null);props.onChanged();}}
    } catch(cause){if(!signal.aborted)setError(message(cause));}
    finally{if(!signal.aborted)setBusy(false);}
  }
  return <section className="pcb-analysis-result" aria-labelledby="edit-proposal-heading">
    <h3 ref={receiptHeading} id="edit-proposal-heading" tabIndex={-1}>Proposal inspection</h3>
    {error?<p role="alert" className="pcb-assistant-error">{error}</p>:null}{readError?<p role="alert" className="pcb-assistant-error">{readError}</p>:null}{approvalRecoveryError?<div role="alert" className="pcb-assistant-notice"><p className="pcb-assistant-error">{approvalRecoveryError}</p><button type="button" className="pcb-tool" onClick={()=>{if(!window.confirm("Remove all saved assistant requests and drafts for this board? Any unresolved request will need to be recovered from server history."))return;try{clearAssistantRecovery(window.sessionStorage,props.ownerId,props.boardId);setPendingApproval(null);setApprovalRecoveryError("");}catch(cause){setApprovalRecoveryError(message(cause));}}}>Remove invalid assistant recovery for this board</button></div>:null}
    {!receipt?<p role="status">Loading proposal…</p>:<>
      <dl className="pcb-document-facts"><dt>Proposal</dt><dd>{receipt.proposal_id}</dd><dt>Type</dt><dd>{receipt.transaction_kind}</dd><dt>Status</dt><dd>{receipt.status}</dd><dt>Base revision</dt><dd>{receipt.base_revision} · {receipt.base_revision_id}</dd><dt>Changes</dt><dd>{receipt.change_count} changes · {receipt.operation_count} operations</dd><dt>Preview retained until</dt><dd>{new Date(receipt.expires_at).toLocaleString()}</dd></dl>
      {receipt.source?<p>Model draft · {receipt.source.model} · source turn {receipt.source.message_id}</p>:null}
      {receipt.status==="pending_source"?<p role="status">Waiting for the proposing turn to finish. You can review this draft; approval is unavailable.</p>:null}
      {receipt.status==="source_unavailable"?<p>The proposing conversation or turn is no longer available. This draft cannot be approved or committed.</p>:null}
      {stale&&receipt.status==="draft"?<p className="pcb-assistant-notice">This preview belongs to another saved revision. It cannot be approved or committed. Refresh the board and request a new proposal against its current state.</p>:null}
      {props.dirty||props.saving?<p className="pcb-assistant-notice">Local edits or a save are pending. Approval and commit are paused. Save or resolve your local draft first; a new saved revision requires a new proposal.</p>:null}
      {receipt.transaction_id?<EditTransactionView key={receipt.transaction_id} {...props} id={receipt.transaction_id} onPreview={props.onChanged}/>:null}
      {expired||["dismissed","logout","expired","source_unavailable"].includes(receipt.status)?<p>The preview body is unavailable. Its receipt and any committed transaction remain available.</p>:null}
      {snapshot?<>
        <h4>Rationale</h4><p>{snapshot.artifact.intent.rationale}</p><h4>Claimed benefit</h4><p>{snapshot.artifact.intent.expected_benefit}</p><h4>Risks</h4>
        {snapshot.artifact.intent.risks.length?<ul>{snapshot.artifact.intent.risks.map((risk,index)=><li key={index}>{risk}</li>)}</ul>:<p>No risks were supplied with this proposal. This does not establish safety.</p>}
        <EditComparison before={snapshot.before} after={snapshot.artifact.preview} selected={selectedChange}/>
        <section aria-label="Exact changes"><h4>Exact changes</h4><p>All coordinates and dimensional values below retain integer nanometres. Select a change to inspect its complete before and after values.</p>
          <ul className="pcb-edit-list">{snapshot.artifact.changes.slice(page*20,page*20+20).map((change,index)=><li key={page*20+index}><button type="button" className="pcb-tool" aria-pressed={selected===page*20+index} onClick={()=>{setSelected(page*20+index);setDetail(null);setChangeError("");}}>{changeLabel(change,snapshot.before,snapshot.artifact.preview)} · {change.kind}{change.fields.length?` · ${change.fields.join(", ")}`:""}</button></li>)}</ul>
          <div className="pcb-edit-actions"><button type="button" className="pcb-tool" disabled={!page} onClick={()=>setPage(value=>value-1)}>Previous changes</button><span>Page {page+1} of {Math.ceil(receipt.change_count/20)}</span><button type="button" className="pcb-tool" disabled={(page+1)*20>=receipt.change_count} onClick={()=>setPage(value=>value+1)}>Next changes</button></div>
          {changeError?<p role="alert">{changeError}</p>:null}
          {selected!==null?<div aria-label="Selected exact change">{detail&&detail.index===selected?<ExactChangeValues detail={detail}/>:<p role="status">Loading exact change…</p>}</div>:null}
        </section>
        <details open><summary>Preview checks and limitations</summary><p>Executed rules: {snapshot.artifact.checks.rules.map(rule=>rule.rule_id).join(", ")}</p><p>Engine SHA-256: <code>{snapshot.artifact.checks.engine_sha256}</code></p>
          <EditChecks report={snapshot.artifact.checks.baseline} label="Baseline checks"/><EditChecks report={snapshot.artifact.checks.proposed} label="Proposed checks"/>
          {snapshot.artifact.checks.bound_analyses?.length?<EditPreviewAnalyses analyses={snapshot.artifact.checks.bound_analyses} acknowledged={analysisAcks} disabled={busy||!canWrite||Boolean(activeGrant)||Boolean(pendingApproval)} onAcknowledge={acknowledgeAnalysis}/>:null}
          <h4>Not run</h4><ul>{snapshot.artifact.checks.not_run.map(item=><li key={item.analysis}>{item.analysis}: {item.reason}</li>)}</ul><p>Post-commit checks have not run for this preview.</p>
        </details>
        <EditProposalSpice key={`${props.ownerId}:${receipt.proposal_id}`} ownerId={props.ownerId} receipt={receipt} disabled={!canWrite||Boolean(activeGrant)||Boolean(pendingApproval)||busy} acknowledged={spiceAcks} onAcknowledge={acknowledgeSpice} onReadiness={updateSpiceReadiness} onStarted={invalidateLocalGrant}/>
        <details><summary>Immutable preview fingerprints</summary><dl className="pcb-document-facts"><dt>Payload SHA-256</dt><dd>{receipt.payload_sha256}</dd><dt>Base SHA-256</dt><dd>{receipt.base_sha256}</dd><dt>Proposed SHA-256</dt><dd>{receipt.preview_sha256}</dd><dt>Checks SHA-256</dt><dd>{snapshot.artifact.checks_sha256}</dd></dl></details>
        {["draft","pending_source"].includes(receipt.status)?<fieldset disabled={busy} aria-label="Explicit edit authorization"><legend>Authorize this exact {receipt.transaction_kind==="undo"?"undo":"edit"}</legend>
          {!analysesAcknowledged?<p>Review and acknowledge each requested scenario calculation and completed baseline/proposed SPICE comparison. Wait for running solver jobs to finish.</p>:null}
          <label className="pcb-assistant-consent"><input type="checkbox" checked={ack} disabled={!canWrite||Boolean(activeGrant)||Boolean(pendingApproval)||spiceReadiness.pending} onChange={event=>setAck(event.target.checked)}/>{EDIT_PROPOSAL_RISK_ACKNOWLEDGEMENT}</label>
          {pendingApproval?<section className="pcb-assistant-notice" aria-label="Unconfirmed approval request"><h5>Recover an interrupted approval</h5><p>The exact acknowledged request is saved for 24 hours. Retry it to recover the same short-lived grant if the server issued one. Its credential was not saved; committing remains a separate explicit action.</p>{!approvalRetryReady?<p role="alert">The saved request does not match the currently inspected checks or completed SPICE evidence. Discard it and review the current preview again.</p>:null}<button type="button" className="pcb-tool" disabled={!canWrite||busy||!approvalRetryReady||Boolean(props.recovery)} onClick={()=>void action("approve")}>{busy?"Recovering approval…":"Retry saved approval request"}</button><button type="button" className="pcb-tool" disabled={busy} onClick={()=>void action("discard-approval")}>Discard request and re-review</button></section>:activeGrant?<><p role="status">Approved until {new Date(activeGrant.expires_at).toLocaleTimeString()}. Commit applies only to this preview and base revision.</p><button type="button" className="pcb-tool" disabled={!canWrite||!ack||!analysesAcknowledged} onClick={()=>void action("commit")}>{busy?"Committing…":props.recovery?"Retry approved commit":`Commit approved ${receipt.transaction_kind==="undo"?"undo":"edit"}`}</button></>:<button type="button" className="pcb-tool" disabled={!canWrite||!ack||!analysesAcknowledged||Boolean(props.recovery)||Boolean(pendingApproval)} onClick={()=>void action("approve")}>Approve this preview</button>}
          {grant&&!activeGrant?<p>The approval expired. Review and approve again.</p>:null}
          <button type="button" className="pcb-tool" onClick={()=>void action("revoke")}>Revoke approval</button><button type="button" className="pcb-tool" onClick={()=>void action("dismiss")}>Dismiss proposal</button>
          <p>Approval credentials stay in memory and are cleared when this review closes or the editor state changes. Closing during a commit does not cancel a saved transaction; use commit recovery to check its outcome.</p>
        </fieldset>:null}
      </>:!expired&&receipt.status==="draft"&&!readError?<p role="status">Loading and verifying preview snapshots…</p>:null}
    </>}
  </section>;
}

function changeLabel(change:EditChange,before:CanonicalBoard,after:CanonicalBoard) {
  if(change.path.length!==2||change.path[1]==="$order")return change.path.join(" / ");
  const rows=(board:CanonicalBoard)=>board[change.path[0] as keyof CanonicalBoard];
  const find=(board:CanonicalBoard)=>{const list=rows(board);return Array.isArray(list)?list.find(item=>typeof item==="object"&&item!==null&&"id" in item&&item.id===change.path[1]) as {reference?:string;name?:string}|undefined:undefined;};
  const entity=find(after)??find(before);return `${change.path[0]} · ${entity?.reference??entity?.name??change.path[1]}`;
}

const ExactChangeValues=memo(function ExactChangeValues({detail}:{detail:{before:unknown;after:unknown}}) {
  return <><h5>Before · exact values</h5><pre tabIndex={0}>{JSON.stringify(detail.before,null,2)}</pre><h5>After · exact values</h5><pre tabIndex={0}>{JSON.stringify(detail.after,null,2)}</pre></>;
});
