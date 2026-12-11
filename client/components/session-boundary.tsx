"use client";

import {useEffect,useRef,useState,type ReactNode} from "react";
import {flushSync} from "react-dom";
import {createSessionBoundary,LOCAL_IDENTITY_CHANGE,SESSION_GENERATION_KEY,SESSION_LOCK} from "@/lib/session-identity";
import {clearAllAssistantRecovery} from "@/lib/assistant-command-recovery";

export function SessionBoundary({children}:{children:ReactNode}){
  const [phase,setPhase]=useState<"ready"|"changed"|"unavailable">("ready");
  const boundary=useRef<ReturnType<typeof createSessionBoundary>|null>(null);
  useEffect(()=>{
    let active=true;
    const current=createSessionBoundary({
      read:()=>window.localStorage.getItem(SESSION_GENERATION_KEY)??"",
      invalidate:(reason,synchronous)=>{
        const update=()=>{if(active)setPhase(reason);};
        // Storage/focus/page lifecycle events must remove the old DOM before
        // waiting on the other tab. Initial setup errors run after the effect.
        if(synchronous)flushSync(update);else queueMicrotask(update);
      },
      settled:async signal=>{
        if(!navigator.locks)throw new Error("Session coordination is unavailable");
        await navigator.locks.request(SESSION_LOCK,{mode:"shared",signal},()=>undefined);
      },
      navigate:()=>window.location.replace("/"),
    });
    boundary.current=current;
    const storage=(event:StorageEvent)=>{
      if(event.key===SESSION_GENERATION_KEY||event.key===null){try{clearAllAssistantRecovery(window.sessionStorage);}catch{/* Session boundary still invalidates rendered account data. */}current.check();}
    };
    const check=()=>current.check(),local=()=>{try{clearAllAssistantRecovery(window.sessionStorage);}catch{/* Session boundary still invalidates rendered account data. */}current.acknowledgeLocal();};
    window.addEventListener("storage",storage);
    window.addEventListener("focus",check);
    window.addEventListener("pageshow",check);
    document.addEventListener("visibilitychange",check);
    window.addEventListener(LOCAL_IDENTITY_CHANGE,local);
    return()=>{
      active=false;current.dispose();boundary.current=null;
      window.removeEventListener("storage",storage);
      window.removeEventListener("focus",check);
      window.removeEventListener("pageshow",check);
      document.removeEventListener("visibilitychange",check);
      window.removeEventListener(LOCAL_IDENTITY_CHANGE,local);
    };
  },[]);
  if(phase==="ready")return children;
  return <main className="screen-loading">
    <div className="load-error" role={phase==="changed"?"status":"alert"} aria-label="Session changed"><h1>Your session changed.</h1>{phase==="changed"?<p>Finish signing in or out in the other tab. Your current workspace will open when it finishes.</p>:<><p>Session state could not be verified. Enable site storage and finish signing in or out in the other tab, then try again.</p><button type="button" className="button button-primary" onClick={()=>boundary.current?.retry()}>Check current session</button></>}</div>
  </main>;
}
