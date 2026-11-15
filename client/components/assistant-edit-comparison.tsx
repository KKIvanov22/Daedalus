"use client";

import { memo, useEffect, useMemo, useRef, useState } from "react";
import type { CanonicalBoard, PointNm } from "@/lib/contracts";
import type { EditChange } from "@/lib/assistant-proposal-contracts";
import { drawBoardCanvas } from "./board-canvas";
import { buildIssueTargets } from "./issue-navigation";

type Bounds={minX:number;minY:number;maxX:number;maxY:number};
const Snapshot=memo(function Snapshot({board,label,bounds,zoom,selected,focus}: {board:CanonicalBoard;label:string;bounds:Bounds;zoom:number;selected:string|null;focus:PointNm|null}) {
  const canvas=useRef<HTMLCanvasElement>(null);
  const targets=useMemo(()=>buildIssueTargets(board),[board]);
  useEffect(()=>{
    const element=canvas.current;if(!element)return;
    const render=()=>{
      const rect=element.getBoundingClientRect(),scale=Math.min(rect.width/Math.max(1,bounds.maxX-bounds.minX),rect.height/Math.max(1,bounds.maxY-bounds.minY))*.8*zoom;
      const pan=focus&&zoom>1?{x:((bounds.minX+bounds.maxX)/2-focus.x)*scale,y:((bounds.minY+bounds.maxY)/2-focus.y)*scale}:{x:0,y:0};
      drawBoardCanvas(element,board,zoom,pan,1_000_000,null,null,{active:false,selectedIndex:null,vertices:null,valid:true},null,
        new Set(selected?[selected]:[]),null,null,null,[],targets,null,0,"2d",new Set(),[],undefined,null,false,null,null,null,selected?[{id:selected,entity_type:"component",style:"selected"}]:[],bounds);
    };
    const observer=new ResizeObserver(render);observer.observe(element);render();return()=>observer.disconnect();
  },[board,bounds,zoom,selected,focus,targets]);
  return <figure><figcaption>{label}</figcaption><canvas ref={canvas} role="img" aria-label={`${label} board geometry`} /></figure>;
});

export function EditComparison({before,after,selected}: {before:CanonicalBoard;after:CanonicalBoard;selected:EditChange|null}) {
  const [zoom,setZoom]=useState(1);
  const bounds=useMemo(()=>{
    const points=[...before.outline.vertices,...after.outline.vertices];
    return points.reduce((result,p)=>({minX:Math.min(result.minX,p.x),minY:Math.min(result.minY,p.y),maxX:Math.max(result.maxX,p.x),maxY:Math.max(result.maxY,p.y)}),{minX:Infinity,minY:Infinity,maxX:-Infinity,maxY:-Infinity});
  },[before,after]);
  const entity=selected?.path.length===2&&selected.path[1]!=="$order"?selected.path[1]:null;
  const focus=useMemo(()=>entity?(buildIssueTargets(after).get(entity)??buildIssueTargets(before).get(entity))?.position??null:null,[entity,before,after]);
  return <section aria-label="Exact board comparison">
    <h4>Before and proposed geometry</h4>
    <p>The saved snapshots use the same scale. Copper zones show their boundaries; actual fill and connection findings are listed in the checks.</p>
    <div className="pcb-edit-actions"><button type="button" className="pcb-tool" onClick={()=>setZoom(value=>Math.min(16,value*2))} disabled={zoom>=16}>Zoom comparison in</button><button type="button" className="pcb-tool" onClick={()=>setZoom(value=>Math.max(1,value/2))} disabled={zoom<=1}>Zoom comparison out</button><button type="button" className="pcb-tool" onClick={()=>setZoom(1)}>Fit comparison</button></div>
    <div className="pcb-edit-comparison"><Snapshot board={before} label="Before" bounds={bounds} zoom={zoom} selected={entity} focus={focus}/><Snapshot board={after} label="Proposed" bounds={bounds} zoom={zoom} selected={entity} focus={focus}/></div>
  </section>;
}
