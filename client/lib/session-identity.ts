export const SESSION_GENERATION_KEY = "pcb-session-generation-v1";
export const SESSION_LOCK = "pcb-session-v1";
export const LOCAL_IDENTITY_CHANGE = "pcb-local-identity-change-v1";

type BoundaryReason = "changed" | "unavailable";
type BoundaryEnvironment = {
  read: () => string;
  invalidate: (reason:BoundaryReason,synchronous:boolean) => void;
  settled: (signal:AbortSignal) => Promise<void>;
  navigate: () => void;
};

/** One document lifetime; a failed/aborted wait never restores cached views. */
export function createSessionBoundary(environment:BoundaryEnvironment){
  let active=true,blocked=false,waiting=false,baseline="";
  const controller=new AbortController();
  const invalidate=(reason:BoundaryReason,synchronous=true)=>{
    if(!active)return;
    blocked=true;
    environment.invalidate(reason,synchronous);
  };
  async function settle(){
    if(!active||waiting)return;
    waiting=true;
    try{
      await environment.settled(controller.signal);
      if(active){environment.read();environment.navigate();}
    }catch{
      if(active)invalidate("unavailable");
    }finally{waiting=false;}
  }
  try{baseline=environment.read();}catch{invalidate("unavailable",false);}
  return {
    check(){
      if(!active||blocked)return;
      try{
        if(environment.read()===baseline)return;
        invalidate("changed");void settle();
      }catch{invalidate("unavailable");}
    },
    acknowledgeLocal(){
      // The initiating sign-in/out screen owns its normal result/error UI.
      if(!active||blocked)return;
      try{baseline=environment.read();}catch{invalidate("unavailable");}
    },
    retry(){
      if(!active||!blocked||waiting)return;
      try{environment.read();invalidate("changed");void settle();}catch{invalidate("unavailable");}
    },
    dispose(){active=false;controller.abort();},
  };
}
