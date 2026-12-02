"use client";
import type { CatalogCondition, CatalogFieldFilter } from "@/lib/assistant-catalog-contracts";
import { ReviewSelect,ReviewText } from "./assistant-catalog-form-controls";

type Scope = NonNullable<CatalogFieldFilter["condition_scope"]>;
export function CatalogConditionsEditor({value,units,prefix,statusLabel,onChange,requireComplete=false}:{value:Scope;units:string[];prefix:string;statusLabel:string;onChange:(value:Scope)=>void;requireComplete?:boolean}) {
  const label=prefix.toLowerCase();
  return <><ReviewSelect label={statusLabel} value={value.status} choices={requireComplete?["complete"]:["complete","partial","unspecified","not_applicable"]} onChange={status=>onChange({...value,status:status as Scope["status"]})} />
    <p>Complete/partial scopes require conditions; unspecified/not applicable require none. Condition predicates must match the reviewed scope exactly.</p>
    {value.conditions.map((condition,index)=><fieldset key={index}><legend>{prefix} condition {index+1}</legend><ConditionEditor value={condition} units={units} prefix={prefix} onChange={next=>onChange({...value,conditions:value.conditions.map((item,i)=>i===index?next:item)})} /><button type="button" className="pcb-tool" onClick={()=>onChange({...value,conditions:value.conditions.filter((_,i)=>i!==index)})}>Remove {label} condition {index+1}</button></fieldset>)}
    <div className="pcb-document-controls"><button type="button" className="pcb-tool" disabled={value.conditions.length>=16} onClick={()=>onChange({...value,conditions:[...value.conditions,{kind:"quantity",key:"",relation:"eq",value:"",unit:""}]})}>Add {label} quantity condition</button><button type="button" className="pcb-tool" disabled={value.conditions.length>=16} onClick={()=>onChange({...value,conditions:[...value.conditions,{kind:"text",key:"",value:""}]})}>Add {label} text condition</button></div>
  </>;
}
function ConditionEditor({value,units,prefix,onChange}:{value:CatalogCondition;units:string[];prefix:string;onChange:(value:CatalogCondition)=>void}) {
  return <><ReviewText label={`${prefix} condition key`} value={value.key} max={64} onChange={key=>onChange({...value,key})} /><ReviewText label={`${prefix} condition value`} value={value.value} max={value.kind==="quantity"?38:500} literal={value.kind==="quantity"} onChange={text=>onChange({...value,value:text})} />{value.kind==="quantity"?<><ReviewSelect label={`${prefix} condition relation`} value={value.relation} choices={["eq","le","lt","ge","gt"]} onChange={relation=>onChange({...value,relation:relation as typeof value.relation})} /><ReviewSelect label={`${prefix} condition unit`} value={value.unit} choices={units} onChange={unit=>onChange({...value,unit})} /></>:null}</>;
}
