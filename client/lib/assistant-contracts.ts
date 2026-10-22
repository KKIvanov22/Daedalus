export type AssistantEntityType = "component" | "net" | "trace" | "via" | "pad" | "rule_violation" | "area";
export type AssistantHighlight = { entity_type: AssistantEntityType; id: string; style: "warning" | "context" | "success" | "selected" };
export type AssistantAction = { type: "focus_entity"; entity_type: AssistantEntityType; id: string } | { type: "request_analysis"; analysis: string; target_id: string } | { type: "show_proposal"; proposal_id: string };
export type AssistantResponse = {
  schema: "dcp/1.0"; kind: "assistant_response"; board_id: string; rev: number;
  answer_markdown: string; certainty: "confirmed" | "estimated" | "hypothesis" | "insufficient_evidence";
  evidence_ids: string[]; highlights: AssistantHighlight[]; actions: AssistantAction[];
  limitations: string[]; proposal_id: string | null;
};
export type AssistantMessage = {
  message_id: string; session_id: string;
  status: "pending" | "running" | "completed" | "cancelled" | "failed" | "stale";
  request: { expected_rev: number; text: string; selected: string[] };
  response: AssistantResponse | null; error_code: string | null; model: string | null;
  usage: { input_tokens?: number; output_tokens?: number; total_tokens?: number; billing_uncertain?: boolean };
  created_at: string;
};
export type AssistantSession = { session_id: string; board_id: string; provider_consent: boolean; provider_binding?: string | null; created_at: string; retention_days: number | null; expires_at: string | null; retention_policy: { default_days: number; max_days: number } };
export type AssistantHistory = AssistantSession & { messages: AssistantMessage[]; next_cursor: string | null; event_sequence: number };
export type AssistantCapabilities = { ready: boolean; provider?: string; model?: string; provider_host?: string; provider_binding?: string; error_code?: string; providers: string[]; requires_provider_consent: boolean; retention_policy: { default_days: number; max_days: number } };
export type AssistantEvent = { sequence: number; type: string; message_id: string | null; payload: Record<string, unknown> };
export type AssistantEvidence = { call_id: string; tool: string; duration_ms: number; result: { schema: "dcp/1.0"; kind: "tool_result"; call_id: string; board_id: string; rev: number; status: string; data: Record<string, unknown>; evidence: string[]; warnings: string[] } };
