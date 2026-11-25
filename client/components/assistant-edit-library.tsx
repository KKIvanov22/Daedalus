"use client";

import { useEffect, useRef, useState } from "react";
import { clientApi, ClientApiError } from "@/lib/client-api";
import { editApi } from "@/lib/assistant-proposal-api";
import { decodeEditRecovery, assertEditCommitResult } from "@/lib/assistant-proposal-integrity";
import type { EditCommitIdentity, EditPage, EditReceipt, EditTransaction } from "@/lib/assistant-proposal-contracts";
import { EditProposalDetail } from "./assistant-edit-proposal";
import { EditTransactionView } from "./assistant-edit-transaction";

export type EditEditorState={boardId:string;revisionId:string;revision:number;dirty:boolean;saving:boolean;disabled:boolean;onRefresh:()=>Promise<void>};
const message=(cause:unknown)=>cause instanceof Error?cause.message:"Unable to inspect assistant edits.";

export function AssistantEditLibrary(props:EditEditorState&{onClose:()=>void;preferredId?:string|null}) {
  const dialog=useRef<HTMLDialogElement>(null),lifetime=useRef<AbortController|null>(null);
  const commitInFlight=useRef(false);
  const [owner,setOwner]=useState(""),[selected,setSelected]=useState(props.preferredId??"");
  const [cursors,setCursors]=useState<string[]>([]),[refresh,setRefresh]=useState(0);
  const [snapshot,setSnapshot]=useState<{scope:string;page:EditPage}|null>(null);
  const [historySelection,setHistorySelection]=useState<string|null>(null),[historyCursors,setHistoryCursors]=useState<string[]>([]);
  const [history,setHistory]=useState<{scope:string;transactions:EditTransaction[];next_cursor:string|null}|null>(null),[historyError,setHistoryError]=useState("");
  const [error,setError]=useState(""),[notice,setNotice]=useState("");
  const [recovery,setRecovery]=useState<EditCommitIdentity|null>(null),[recovering,setRecovering]=useState(false);
  const [recoveryError,setRecoveryError]=useState("");
  const cursor=cursors.at(-1),scope=cursor??"",page=snapshot?.scope===scope?snapshot.page:null;
  const historyCursor=historyCursors.at(-1),historyScope=historyCursor??"",historyPage=history?.scope===historyScope?history:null;
  const key=owner?`pcb-assistant-commit-v1:${owner}:${props.boardId}`:"";
  useEffect(()=>{
    const controller=new AbortController();lifetime.current=controller;dialog.current?.showModal();
    void clientApi.session().then(user=>{
      if(controller.signal.aborted)return;
      setOwner(user.user_id);
      try {setRecovery(decodeEditRecovery(sessionStorage.getItem(`pcb-assistant-commit-v1:${user.user_id}:${props.boardId}`),user.user_id,props.boardId));}
      catch(cause){setRecoveryError(message(cause));}
    }).catch(cause=>{if(!controller.signal.aborted)setError(message(cause));});
    return()=>{controller.abort();lifetime.current=null;};
  },[props.boardId]);
  useEffect(()=>{
    const controller=new AbortController();
    void editApi.list(props.boardId,cursor,controller.signal).then(result=>{
      if(controller.signal.aborted)return;
      setSnapshot({scope,page:result});setError("");setSelected(current=>current||result.proposals[0]?.proposal_id||"");
    }).catch(cause=>{if(!controller.signal.aborted)setError(message(cause));});
    return()=>controller.abort();
  },[props.boardId,cursor,scope,refresh]);
  useEffect(()=>{
    const controller=new AbortController();
    void editApi.history(props.boardId,historyCursor,controller.signal).then(result=>{
      if(controller.signal.aborted)return;
      if(result.board_id!==props.boardId)throw new Error("Transaction history belongs to another board.");
      setHistory({scope:historyScope,...result});setHistoryError("");
    }).catch(cause=>{if(!controller.signal.aborted)setHistoryError(message(cause));});
    return()=>controller.abort();
  },[props.boardId,historyCursor,historyScope,refresh]);

  function saveAttempt(value:EditCommitIdentity) {
    if(!key||recoveryError)throw new Error("Commit recovery storage is unavailable. Resolve it before committing.");
    if(recovery&&recovery.client_request_id!==value.client_request_id)throw new Error("Resolve the earlier commit before starting another.");
    sessionStorage.setItem(key,JSON.stringify(value));setRecovery(value);
  }
  function clearAttempt(){sessionStorage.removeItem(key);setRecovery(null);setRecoveryError("");}
  function changed(receipt?:EditReceipt){if(receipt){setSelected(receipt.proposal_id);setHistorySelection(null);}setCursors([]);setHistoryCursors([]);setRefresh(value=>value+1);}
  async function commitAttempt(identity:EditCommitIdentity,token:string) {
    const signal=lifetime.current?.signal;if(!signal||commitInFlight.current)return;
    commitInFlight.current=true;setError("");
    try {
      saveAttempt(identity);
      const result=await editApi.commit(identity,token,signal);
      signal.throwIfAborted();assertEditCommitResult(result,identity);
      clearAttempt();changed();await props.onRefresh();
    } catch(cause){if(!signal.aborted)setError(message(cause));}
    finally{commitInFlight.current=false;}
  }
  async function recovered(result:EditTransaction) {
    if(!recovery)throw new Error("No commit recovery identity is selected.");
    assertEditCommitResult(result,recovery);
    clearAttempt();setSelected(result.proposal_id);setHistorySelection(result.transaction_id);changed();setNotice(`Commit recorded as revision ${result.committed_revision}.`);await props.onRefresh();
  }
  async function recover(revoke=false) {
    const signal=lifetime.current?.signal;if(!recovery||!signal||recovering)return;
    setRecovering(true);setError("");setNotice("");
    try {
      if(revoke){await editApi.revoke(recovery,signal);if(signal.aborted)return;clearAttempt();changed();setNotice("Pending approval revoked. Any completed transaction remains in committed history.");}
      else {const result=await editApi.commit(recovery,null,signal);if(!signal.aborted)await recovered(result);}
    } catch(cause){if(!signal.aborted)setError(cause instanceof ClientApiError&&cause.status===403?"No saved commit was found for this request. Revoke its pending approval before starting another commit.":message(cause));}
    finally{if(!signal.aborted)setRecovering(false);}
  }
  return <dialog ref={dialog} className="pcb-assistant-evidence-dialog pcb-analysis-dialog pcb-edit-library" aria-labelledby="edit-library-heading" onCancel={event=>{event.preventDefault();props.onClose();}}>
    <header className="pcb-edit-heading"><h2 id="edit-library-heading">Assistant edits</h2><button type="button" className="pcb-tool" onClick={props.onClose} autoFocus>Close assistant edits</button></header>
    <p>Inspect saved proposals before authorizing changes. Approval applies to one exact preview and board revision.</p>
    {error?<p role="alert" className="pcb-assistant-error">{error}</p>:null}{notice?<p role="status">{notice}</p>:null}
    {recoveryError?<div role="alert"><p>{recoveryError}</p><button type="button" className="pcb-tool" onClick={()=>{try{sessionStorage.removeItem(key);setRecoveryError("");}catch(cause){setRecoveryError(message(cause));}}}>Remove invalid recovery record</button></div>:null}
    {recovery?<section aria-label="Uncertain commit recovery" className="pcb-assistant-notice"><h3>Check a previous commit</h3><p>A commit request may have reached the server. Check its original identity before sending another. No approval credential is stored in your browser.</p>
      <p>Proposal {recovery.proposal_id}</p><button className="pcb-tool" type="button" disabled={recovering} onClick={()=>void recover()}>Check saved commit</button><button className="pcb-tool" type="button" disabled={recovering} onClick={()=>void recover(true)}>Revoke pending approval</button>
    </section>:null}
    <div className="pcb-edit-actions"><button type="button" className="pcb-tool" onClick={()=>changed()}>Refresh proposals</button><button type="button" className="pcb-tool" disabled={props.saving} onClick={()=>{void props.onRefresh().catch(cause=>setError(message(cause)));}}>Refresh editor board</button></div>
    <section aria-label="Saved proposals"><h3>Saved proposals</h3>
      {!page?<p role="status">Loading proposals…</p>:<><ul className="pcb-edit-list">{page.proposals.map(receipt=><li key={receipt.proposal_id}><button type="button" className="pcb-tool" aria-pressed={!historySelection&&selected===receipt.proposal_id} onClick={()=>{setSelected(receipt.proposal_id);setHistorySelection(null);}}>{receipt.transaction_kind==="undo"?"Undo":"Edit"} · revision {receipt.base_revision} · {receipt.status} · {new Date(receipt.created_at).toLocaleString()} · {receipt.proposal_id.slice(0,8)}</button></li>)}</ul>{!page.proposals.length?<p>No saved proposals for this board.</p>:null}
      <div className="pcb-edit-actions"><button type="button" className="pcb-tool" disabled={!cursors.length} onClick={()=>setCursors(value=>value.slice(0,-1))}>Newer proposals</button><button type="button" className="pcb-tool" disabled={!page.next_cursor} onClick={()=>setCursors(value=>[...value,page.next_cursor!])}>Older proposals</button></div></>}
    </section>
    <section aria-label="Committed edit history"><h3>Committed edit history</h3><p>Saved transactions remain available after preview receipts expire.</p>
      {historyError?<p role="alert">{historyError}</p>:null}
      {!historyPage?<p role="status">Loading committed history…</p>:<><ul className="pcb-edit-list">{historyPage.transactions.map(tx=><li key={tx.transaction_id}><button type="button" className="pcb-tool" aria-pressed={historySelection===tx.transaction_id} onClick={()=>setHistorySelection(tx.transaction_id)}>Inspect {tx.transaction_kind} revision {tx.committed_revision} · {tx.transaction_id.slice(0,8)}</button></li>)}</ul>{!historyPage.transactions.length?<p>No committed assistant transactions.</p>:null}
        <div className="pcb-edit-actions"><button type="button" className="pcb-tool" disabled={!historyCursors.length} onClick={()=>setHistoryCursors(value=>value.slice(0,-1))}>Newer transactions</button><button type="button" className="pcb-tool" disabled={!historyPage.next_cursor} onClick={()=>setHistoryCursors(value=>[...value,historyPage.next_cursor!])}>Older transactions</button></div>
      </>}
    </section>
    {historySelection&&owner?<EditTransactionView key={`${historySelection}:${props.revisionId}:${props.dirty}:${props.saving}:${props.disabled}:${refresh}`} {...props} id={historySelection} ownerId={owner} onPreview={changed}/>:selected&&owner?<EditProposalDetail key={`${selected}:${props.revisionId}:${props.dirty}:${props.saving}:${props.disabled}:${refresh}`} {...props} id={selected} ownerId={owner} recovery={recovery} recoveryBlocked={Boolean(recoveryError)} commitAttempt={commitAttempt} onChanged={changed}/>:null}
  </dialog>;
}
