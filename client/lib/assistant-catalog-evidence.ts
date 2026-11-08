import type { AssistantEvidence } from "./assistant-contracts";

export type CatalogEvidenceRecord = {partId:string;revisionId:string;sha256:string;mpn:string;version:number;projectId:string};
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const object = (value:unknown):Record<string,unknown>|null => value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string,unknown> : null;

export function catalogEvidenceRecords(run:AssistantEvidence,boardId:string):CatalogEvidenceRecord[] {
  if(!["get_component_specs","search_component_catalog","get_component_spec_detail","compare_component_specs"].includes(run.tool) || run.result.board_id !== boardId || !["ok","partial"].includes(run.result.status)) return [];
  const data=run.result.data;
  if(data.schema !== "catalog_tool/1" || typeof data.project_id !== "string" || !uuid.test(data.project_id) || !Array.isArray(data.catalog_records) || data.catalog_records.length > 5) return [];
  const values:CatalogEvidenceRecord[]=[],seen=new Set<string>();
  for(const entry of data.catalog_records) {
    const item=object(entry);
    if(!item || typeof item.part_id !== "string" || !uuid.test(item.part_id) || typeof item.revision_id !== "string" || !uuid.test(item.revision_id) || typeof item.sha256 !== "string" || !/^[0-9a-f]{64}$/.test(item.sha256) || typeof item.mpn !== "string" || !item.mpn || Array.from(item.mpn).length > 128 || typeof item.version !== "number" || !Number.isSafeInteger(item.version) || item.version < 1 || !["reviewed","withdrawn"].includes(String(item.state))) continue;
    const key=item.part_id+":"+item.revision_id;
    if(seen.has(key)) continue;
    seen.add(key);values.push({partId:item.part_id,revisionId:item.revision_id,sha256:item.sha256,mpn:item.mpn,version:item.version,projectId:data.project_id});
  }
  return values;
}
