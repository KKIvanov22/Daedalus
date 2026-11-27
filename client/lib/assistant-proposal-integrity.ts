import type { EditArtifact, EditCommitIdentity, EditModelSource, EditReceipt, EditTransaction } from "./assistant-proposal-contracts";
import type { CanonicalBoard } from "./contracts";
import { assertPreviewAnalyses } from "./assistant-proposal-analysis-integrity.ts";

export async function editDigest(bytes:Uint8Array<ArrayBuffer>) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),item=>item.toString(16).padStart(2,"0")).join("");
}

export function parseEditJson(text:string):unknown {
  return JSON.parse(text,(_key,value:unknown)=>{
    if(typeof value==="number"&&(!Number.isFinite(value)||Math.abs(value)>Number.MAX_SAFE_INTEGER))
      throw new Error("This snapshot contains values outside the editor’s exact numeric range. It cannot be approved in this editor.");
    return value;
  });
}

export function assertEditBoard(value:CanonicalBoard,boardId:string,revision:number) {
  if (!value || value.id!==boardId || value.revision!==revision || value.schema_version!==1 || !Array.isArray(value.outline?.vertices) || value.outline.vertices.length<3 ||
      !value.outline.vertices.every(point=>Number.isSafeInteger(point.x)&&Number.isSafeInteger(point.y)) ||
      ![value.layers,value.components,value.terminals,value.nets,value.traces,value.vias,value.component_definitions,value.footprint_definitions].every(Array.isArray))
    throw new Error("The preview board does not match its saved identity and revision.");
}

export function assertEditSource(expected:EditModelSource|null|undefined,actual:EditModelSource|null|undefined) {
  if(expected==null&&actual==null)return;
  const keys=["session_id","message_id","call_id","arguments_sha256","request_sha256","model","provider_binding","consent_generation"] as const;
  const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,sha=/^[0-9a-f]{64}$/;
  for(const value of [expected,actual]) {
    if(!value||typeof value!=="object"||Array.isArray(value)||Object.keys(value).length!==keys.length||!keys.every(key=>Object.hasOwn(value,key))||
      ![value.session_id,value.message_id].every(id=>typeof id==="string"&&uuid.test(id))||
      ![value.arguments_sha256,value.request_sha256,value.provider_binding].every(digest=>typeof digest==="string"&&sha.test(digest))||
      typeof value.call_id!=="string"||!value.call_id.trim()||value.call_id.length>255||/[\x00-\x1f\x7f]/.test(value.call_id)||
      typeof value.model!=="string"||!value.model.length||value.model.length>255||!Number.isSafeInteger(value.consent_generation)||value.consent_generation<1)
      throw new Error("The model source does not match this immutable preview.");
  }
  if(!keys.every(key=>expected![key]===actual![key]))throw new Error("The model source does not match this immutable preview.");
}

export async function verifyEditArtifact(bytes:Uint8Array<ArrayBuffer>,receipt:EditReceipt,ownerId:string):Promise<EditArtifact> {
  if(bytes.length!==receipt.payload_bytes || bytes.length>16*1024**2 || await editDigest(bytes)!==receipt.payload_sha256)
    throw new Error("The preview failed its saved size or SHA-256 check.");
  const value=parseEditJson(new TextDecoder("utf-8",{fatal:true}).decode(bytes)) as EditArtifact;
  if(value.schema!=="edit_proposal/1" || value.proposal_id!==receipt.proposal_id || value.owner_user_id!==ownerId || value.project_id!==receipt.project_id || value.board_id!==receipt.board_id ||
    value.base_revision_id!==receipt.base_revision_id || value.base_revision!==receipt.base_revision || value.request_sha256!==receipt.request_sha256 ||
    value.base_sha256!==receipt.base_sha256 || value.preview_sha256!==receipt.preview_sha256 || (value.transaction_kind??"edit")!==receipt.transaction_kind ||
    (value.source_transaction_id??null)!==receipt.source_transaction_id || !/^[a-f0-9]{64}$/.test(value.checks_sha256))
    throw new Error("The preview does not match this owned proposal receipt.");
  assertEditBoard(value.preview,receipt.board_id,receipt.base_revision);
  assertEditSource(receipt.source,value.source);
  if(!value.intent || typeof value.intent.rationale!=="string" || typeof value.intent.expected_benefit!=="string" || !Array.isArray(value.intent.risks) || !value.intent.risks.every(item=>typeof item==="string") ||
    !Array.isArray(value.changes) || value.changes.length!==receipt.change_count || !value.changes.every(item=>Array.isArray(item.path)&&item.path.every(part=>typeof part==="string")&&Array.isArray(item.fields)) ||
    !Array.isArray(value.prepared_operations) || value.prepared_operations.length!==receipt.operation_count || value.checks?.phase!=="preview" || value.checks.post_commit!=="not_run" ||
    !Array.isArray(value.checks.rules) || !Array.isArray(value.checks.not_run) || !/^[a-f0-9]{64}$/.test(value.checks.engine_sha256)) throw new Error("The saved preview contains unsupported intent or check evidence.");
  for(const report of [value.checks.baseline,value.checks.proposed]) {
    if(report?.board_id!==receipt.board_id || report.revision!==receipt.base_revision || !Array.isArray(report.violations)) throw new Error("Preview checks belong to a different board revision.");
  }
  assertPreviewAnalyses(value.checks.bound_analyses,value.intent.analysis_requests,{boardId:receipt.board_id,revisionId:receipt.base_revision_id,revision:receipt.base_revision,baseHash:receipt.base_sha256,previewHash:receipt.preview_sha256});
  return value;
}

/** Recovery stores identifiers/hashes only, never credentials or design content. */
export function decodeEditRecovery(text:string|null,ownerId:string,boardId:string):EditCommitIdentity|null {
  if(!text)return null;
  const value=JSON.parse(text) as EditCommitIdentity;
  const keys=["proposal_id","board_id","owner_user_id","client_request_id","approval_id","expected_revision_id","payload_sha256"];
  if(!value || Object.keys(value).length!==keys.length || !keys.every(key=>Object.hasOwn(value,key)) || value.owner_user_id!==ownerId || value.board_id!==boardId ||
      !/^[a-f0-9]{64}$/.test(value.payload_sha256) || !keys.filter(key=>key!=="payload_sha256").every(key=>typeof value[key as keyof EditCommitIdentity]==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value[key as keyof EditCommitIdentity])))
    throw new Error("The saved commit recovery record is invalid for this account and board.");
  return value;
}

export function assertEditCommitResult(result:EditTransaction,identity:EditCommitIdentity) {
  if(result.proposal_id!==identity.proposal_id||result.client_request_id!==identity.client_request_id||result.approval_id!==identity.approval_id||result.board_id!==identity.board_id||result.base_revision_id!==identity.expected_revision_id||result.payload_sha256!==identity.payload_sha256)
    throw new Error("The saved transaction does not match this approved commit request.");
}
