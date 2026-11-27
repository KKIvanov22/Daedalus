import type { CanonicalBoard } from "./contracts";
import type { EditAnalysisRequest, EditPostCommitAnalysis, EditPreviewAnalysis } from "./assistant-proposal-analysis-contracts";

export type EditModelSource = {session_id:string;message_id:string;call_id:string;arguments_sha256:string;request_sha256:string;model:string;provider_binding:string;consent_generation:number};

export type EditReceipt = {
  schema:"edit_proposal_receipt/1"; proposal_id:string; client_request_id:string; board_id:string; project_id:string;
  base_revision_id:string; base_revision:number; request_sha256:string; base_sha256:string; preview_sha256:string;
  payload_sha256:string; payload_bytes:number; operation_count:number; change_count:number;
  status:"draft"|"pending_source"|"source_unavailable"|"expired"|"dismissed"|"logout"|"committed"; transaction_id:string|null; source?:EditModelSource|null;
  transaction_kind:"edit"|"undo"; source_transaction_id:string|null; created_at:string; expires_at:string; receipt_expires_at:string;
};
export type EditPage = { proposals:EditReceipt[]; next_cursor:string|null; board_id:string };
export type EditViolation = { rule_id:string; category:string; severity:string; message_code:string; human_message:string; entity_ids:string[]; measured_value_nm:number|null; required_value_nm:number|null; location:[number,number]|null; evidence:Record<string,string> };
export type EditReport = { board_id:string; revision:number; violations:EditViolation[] };
export type EditChange = { path:string[]; kind:string; fields:string[]; before_sha256:string|null; after_sha256:string|null };
export type EditArtifact = {
  schema:"edit_proposal/1"; proposal_id:string; owner_user_id:string; project_id:string; board_id:string; base_revision_id:string; base_revision:number;
  request_sha256:string; base_sha256:string; preview_sha256:string; transaction_kind?:"edit"|"undo"; source_transaction_id?:string;
  source?:EditModelSource|null;
  intent:{rationale:string; expected_benefit:string; risks:string[];analysis_requests?:EditAnalysisRequest[]}; prepared_operations:unknown[];
  preview:CanonicalBoard; changes:EditChange[]; checks_sha256:string;
  checks:{ phase:"preview"; engine:string; engine_sha256:string; rules:{rule_id:string;category:string}[]; baseline:EditReport; proposed:EditReport; not_run:{analysis:string;reason:string}[]; post_commit:"not_run";bound_analyses?:EditPreviewAnalysis[] };
};
export type EditApproval = { approval_id:string; proposal_id:string; board_id:string; project_id:string; base_revision_id:string; payload_sha256:string; checks_sha256:string; inverse_sha256:string; expires_at:string; approval_token:string;analysis_acknowledgements?:string[] };
export type EditCommitIdentity = { proposal_id:string; board_id:string; owner_user_id:string; client_request_id:string; approval_id:string; expected_revision_id:string; payload_sha256:string };
export type EditTransaction = {
  transaction_id:string; proposal_id:string; approval_id:string; client_request_id:string; project_id:string; board_id:string;
  transaction_kind:"edit"|"undo"; source_transaction_id:string|null; base_revision_id:string; committed_revision_id:string; committed_revision:number;
  committed_sha256:string; payload_sha256:string; inverse_sha256:string; audit_sha256:string; created_at:string; is_current:boolean;
  post_checks:{status:"pending"|"running"|"completed"|"failed";attempts:number;revision_id:string;result_sha256:string|null;error_code:string|null;finished_at:string|null};
};
export type EditPostChecks = { schema:"edit_post_checks/1"; phase:"post_commit"; transaction_id:string; revision_id:string; board_id:string; revision:number; board_sha256:string; engine_sha256:string; rules:{rule_id:string;category:string}[]; report:EditReport; is_valid:boolean; not_run:{analysis:string;reason:string}[];bound_analyses?:EditPostCommitAnalysis[] };
