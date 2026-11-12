import assert from "node:assert/strict";
import test from "node:test";
import {createSessionBoundary} from "./session-identity.ts";

const tick=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(){
  let generation="A",failed=false;
  let release!:()=>void,reject!:(reason:Error)=>void;
  const waiting=new Promise<void>((resolve,no)=>{release=resolve;reject=no;});
  const events:string[]=[];
  let waits=0,signal:AbortSignal|undefined;
  const boundary=createSessionBoundary({
    read:()=>{if(failed)throw new Error("Storage blocked");return generation;},
    invalidate:(reason,sync)=>events.push(`${reason}:${sync}`),
    settled:async current=>{signal=current;waits++;await waiting;},
    navigate:()=>events.push("navigate"),
  });
  return {boundary,events,release,reject,change:(next:string)=>{generation=next;},fail:(next=true)=>{failed=next;},waits:()=>waits,signal:()=>signal};
}
test("external identity change removes cached views before lock settlement and navigates once",async()=>{
  const f=fixture();f.boundary.check();assert.deepEqual(f.events,[]);
  f.change("B");f.boundary.check();f.boundary.check();
  assert.deepEqual(f.events,["changed:true"]);assert.equal(f.waits(),1);
  f.release();await tick();assert.deepEqual(f.events,["changed:true","navigate"]);
});
test("local acknowledgement preserves initiating result UI and later external checks still invalidate",async()=>{
  const f=fixture();f.change("local-login");f.boundary.acknowledgeLocal();f.boundary.check();assert.deepEqual(f.events,[]);
  f.change("external-logout");f.boundary.check();assert.deepEqual(f.events,["changed:true"]);
  f.boundary.dispose();f.release();await tick();assert.equal(f.signal()?.aborted,true);assert.ok(!f.events.join("|").includes("navigate"));
});
test("storage or lock failure keeps views removed; explicit retry never restores stale children",async()=>{
  const f=fixture();f.fail();f.boundary.check();assert.deepEqual(f.events,["unavailable:true"]);
  f.boundary.retry();assert.equal(f.waits(),0);
  f.fail(false);f.boundary.retry();assert.equal(f.waits(),1);
  f.reject(new Error("Lock failed"));await tick();assert.equal(f.events.at(-1),"unavailable:true");assert.ok(!f.events.join("|").includes("navigate"));
});
test("initial storage failure is deferred for React effect setup and disposed callbacks are inert",()=>{
  const events:string[]=[];
  const boundary=createSessionBoundary({read:()=>{throw new Error("blocked");},invalidate:(reason,sync)=>events.push(`${reason}:${sync}`),settled:async()=>{throw new Error("must not run");},navigate:()=>{throw new Error("must not navigate");}});
  assert.deepEqual(events,["unavailable:false"]);boundary.dispose();boundary.check();boundary.acknowledgeLocal();boundary.retry();assert.deepEqual(events,["unavailable:false"]);
});

test("a storage failure after the lock settles cannot expose a fresh or cached workspace",async()=>{
  const f=fixture();f.change("B");f.boundary.check();f.fail();f.release();await tick();
  assert.deepEqual(f.events,["changed:true","unavailable:true"]);
});

test("an explicit retry after a transient lock error requests a new wait and navigates without restoring children",async()=>{
  let generation="A",waits=0;
  const events:string[]=[];
  const boundary=createSessionBoundary({read:()=>generation,invalidate:reason=>events.push(reason),settled:async()=>{if(++waits===1)throw new Error("transient lock failure");},navigate:()=>events.push("navigate")});
  generation="B";boundary.check();await tick();assert.deepEqual(events,["changed","unavailable"]);
  boundary.retry();await tick();assert.deepEqual(events,["changed","unavailable","changed","navigate"]);assert.equal(waits,2);
});
