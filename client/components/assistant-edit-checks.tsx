"use client";

import { memo, useMemo, useState } from "react";
import type { EditReport } from "@/lib/assistant-proposal-contracts";

export const EditChecks=memo(function EditChecks({report,label}: {report:EditReport;label:string}) {
  const [query,setQuery]=useState(""),[page,setPage]=useState(0);
  const matches=useMemo(()=>report.violations.filter(item=>`${item.category} ${item.severity} ${item.message_code} ${item.human_message} ${item.entity_ids.join(" ")}`.toLowerCase().includes(query.toLowerCase())),[report,query]);
  const count=useMemo(()=>report.violations.filter(item=>item.severity==="error"||item.severity==="fatal").length,[report]);
  return <section aria-label={label} className="pcb-edit-checks">
    <h4>{label}</h4><p>{report.violations.length} findings · {count} errors or fatal findings. {count?"These checks contain unresolved failures.":"No errors in the executed editor rules; this does not establish overall electrical or manufacturing compliance."}</p>
    <label className="field">Search {label.toLowerCase()}<input value={query} onChange={event=>{setQuery(event.target.value);setPage(0);}} type="search"/></label>
    <ol start={page*20+1}>{matches.slice(page*20,page*20+20).map((item,index)=><li key={page*20+index}>
      <strong>{item.severity} · {item.category} · {item.message_code}</strong><p>{item.human_message}</p>
      {item.measured_value_nm!==null||item.required_value_nm!==null?<p>Measured: {item.measured_value_nm??"Not supplied"} nm · Required: {item.required_value_nm??"Not supplied"} nm</p>:null}
      {item.entity_ids.length?<details><summary>Affected IDs</summary><p>{item.entity_ids.join(", ")}</p>{item.location?<p>Location: {item.location.join(", ")} nm</p>:null}<pre>{JSON.stringify(item.evidence,null,2)}</pre></details>:null}
    </li>)}</ol>
    {matches.length>20?<div className="pcb-edit-actions"><button type="button" className="pcb-tool" disabled={page===0} onClick={()=>setPage(value=>value-1)}>Previous findings</button><span>Page {page+1} of {Math.ceil(matches.length/20)}</span><button type="button" className="pcb-tool" disabled={(page+1)*20>=matches.length} onClick={()=>setPage(value=>value+1)}>Next findings</button></div>:null}
  </section>;
});
