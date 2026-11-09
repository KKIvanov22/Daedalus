"use client";
import {useEffect,useRef,useState} from "react";
import {catalogApi} from "@/lib/assistant-catalog-api";
import type {CatalogResponse,CatalogSubmission,CatalogSubmissionPage} from "@/lib/assistant-catalog-contracts";
import {formMessage} from "./assistant-catalog-form-controls";
import {verifyCatalogSubmission} from "@/lib/assistant-catalog-submission-integrity";

export function CatalogSubmissionRecovery({boardId,active,refresh,disabled,onRecorded,onPending}:{boardId:string;active:boolean;refresh:number;disabled:boolean;onRecorded:(result:CatalogResponse)=>void;onPending:(value:boolean)=>void}){
  const [cursors,setCursors]=useState<string[]>([]),[reload,setReload]=useState(0);
  const [snapshot,setSnapshot]=useState<{scope:string;page:CatalogSubmissionPage}|null>(null),[error,setError]=useState("");
  const [selected,setSelected]=useState<CatalogSubmission|null>(null),[busy,setBusy]=useState(false);
  const request=useRef<AbortController|null>(null),heading=useRef<HTMLHeadingElement>(null);
  const before=cursors.at(-1),scope=JSON.stringify([boardId,before,refresh,reload]);
  const page=snapshot?.scope===scope?snapshot.page:null;
  useEffect(()=>()=>request.current?.abort(),[active,boardId]);
  useEffect(()=>{
    if(!active)return;const controller=new AbortController();
    void catalogApi.submissions(boardId,before,controller.signal).then(value=>{
      if(controller.signal.aborted)return;
      if(value.schema!=="catalog_submissions/1"||value.submissions.some(item=>item.board_id!==boardId||item.project_id!==value.project_id))throw new Error("Recovery records do not match this board and project.");
      setSnapshot({scope,page:value});setError("");onPending(value.has_unconfirmed);
    }).catch(cause=>{if(!controller.signal.aborted){setError(formMessage(cause));onPending(true);}});
    return()=>controller.abort();
  },[active,boardId,before,scope,onPending]);
  async function inspect(id:string){
    request.current?.abort();const controller=new AbortController();request.current=controller;setBusy(true);setSelected(null);setError("");
    try{const value=await catalogApi.submission(boardId,id,controller.signal);if(controller.signal.aborted)return;
      await verifyCatalogSubmission(value,boardId,id);
      if(controller.signal.aborted)return;
      if(value.project_id!==page?.project_id)throw new Error("Saved request does not match the selected project.");
      setSelected(value);window.requestAnimationFrame(()=>{heading.current?.focus();heading.current?.scrollIntoView({block:"start"});});
    }catch(cause){if(!controller.signal.aborted)setError(formMessage(cause));}finally{if(request.current===controller)setBusy(false);}
  }
  async function resolve(action:"execute"|"dismiss"){
    if(!selected||disabled)return;
    if(action==="dismiss"&&!window.confirm("Remove this recovery copy? This does not undo any recorded review. An unsubmitted request will no longer be available for retry."))return;
    request.current?.abort();const controller=new AbortController();request.current=controller;setBusy(true);setError("");
    try{
      if(action==="execute"){
        const result=await catalogApi.executeSubmission(boardId,selected,controller.signal);
        if(controller.signal.aborted)return;
        setSelected(current=>current?{...current,status:"recorded",result}:null);onRecorded(result);
      }else{
        const result=await catalogApi.dismissSubmission(boardId,selected,controller.signal);
        if(controller.signal.aborted)return;
        if(result.recorded_result)onRecorded(result.recorded_result);
        setSelected(null);
      }
      setCursors([]);setReload(value=>value+1);
    }catch(cause){if(!controller.signal.aborted){setError(formMessage(cause));setReload(value=>value+1);}}
    finally{if(request.current===controller)setBusy(false);}
  }
  return <section aria-label="Catalog submission recovery" className="pcb-catalog-review-editor">
    <h3>Saved catalog submissions</h3><p>Submitted requests stay on the server for up to {page?.retention_hours??"the configured number of"} hours. Reloading or opening another board never retries them automatically. Sign out, board/project deletion, expiry or dismissal removes these recovery copies; recorded catalog history remains subject to its own lifecycle.</p>
    <button type="button" className="pcb-tool" disabled={busy} onClick={()=>{setCursors([]);setSelected(null);setReload(value=>value+1);}}>Refresh saved submissions</button>
    {error?<p role="alert">{error}</p>:null}
    {page&&!page.submissions.length?<p>No saved submissions for this board.</p>:null}
    <ul className="pcb-document-list">{page?.submissions.map(item=><li key={item.client_request_id}><span>{item.kind} · {item.status} · {item.identity?.mpn??item.part_id} · expires {new Date(item.expires_at).toLocaleString()}</span><button type="button" className="pcb-tool" disabled={busy} onClick={()=>void inspect(item.client_request_id)} aria-label={`Inspect saved submission ${item.client_request_id}`}>Inspect exact saved {item.kind}</button></li>)}</ul>
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={busy||!cursors.length} onClick={()=>{setSelected(null);setCursors(value=>value.slice(0,-1));}}>Newer saved submissions</button><button type="button" className="pcb-tool" disabled={busy||!page?.next_cursor} onClick={()=>{if(page?.next_cursor){setSelected(null);setCursors(value=>[...value,page.next_cursor!]);}}}>Older saved submissions</button></div>
    {selected?<section aria-label="Exact saved catalog submission"><h4 ref={heading} tabIndex={-1}>Saved {selected.kind}: {selected.status}</h4><p>Request {selected.client_request_id} · payload SHA-256 {selected.payload_sha256}</p><details><summary>Inspect complete original request</summary><pre className="pcb-catalog-note">{JSON.stringify(selected.input,null,2)}</pre></details>
      {selected.result?<p>Recorded as version {selected.result.revision.version}. Dismissing this recovery copy does not withdraw it.</p>:<p>This request is unconfirmed. Retrying can submit the original reviewed intent if it was never recorded. Current-head and source checks still apply; no automatic rebase occurs.</p>}
      <button type="button" className="pcb-tool" disabled={busy||disabled} onClick={()=>void resolve("execute")}>{selected.result?"Check recorded catalog submission":"Retry exact saved catalog submission"}</button><button type="button" className="pcb-tool" disabled={busy||disabled} onClick={()=>void resolve("dismiss")}>Dismiss saved catalog submission</button>
      {disabled?<p>Resolve or discard the request in the open editor before using a separate recovery action.</p>:null}
    </section>:null}
  </section>;
}
