import type { AssistantMessage } from "./assistant-contracts";

const rank = (message: AssistantMessage) => message.status === "pending" ? 0 : message.status === "running" ? 1 : 2;

/** A delayed HTTP response must never replace a newer streamed terminal state. */
export function mergeAssistantMessages(current: AssistantMessage[], incoming: AssistantMessage[]): AssistantMessage[] {
  const messages = new Map(current.map(message => [message.message_id, message]));
  for (const message of incoming) {
    const previous = messages.get(message.message_id);
    if (!previous || rank(message) >= rank(previous)) messages.set(message.message_id, message);
  }
  return [...messages.values()].sort((a, b) => a.created_at.localeCompare(b.created_at) || a.message_id.localeCompare(b.message_id));
}

export function assistantErrorMessage(code: string | null): string {
  const messages: Record<string, string> = {
    cancelled: "This turn was stopped.", stale_revision: "The board changed during this turn. Ask again using the current saved revision.",
    provider_consent_required: "Approve the current provider before continuing this conversation.",
    provider_unavailable: "The model provider is unavailable. You can retry as a new turn.",
    provider_http_429: "The model provider is rate-limiting requests. Wait before retrying.",
    provider_http_503: "The model provider is temporarily unavailable. Retry later or change its configured model.",
    provider_http_401: "The model provider rejected its credentials. Check the server configuration.",
    provider_http_403: "The configured key cannot access this model. Check its provider permissions.",
    provider_key_missing: "The model provider key is missing from the server configuration.",
    provider_not_configured: "Configure a model provider on the server to use the assistant.",
    provider_model_missing: "Choose an accessible model in the server configuration.",
    turn_timeout: "This turn reached its time limit. Narrow the question and try again.",
    context_budget_exceeded: "This question exceeded the context budget. Narrow the selection or request fewer details.",
    token_budget_exceeded: "This turn reached its token limit. Narrow the question and try again.",
    tool_budget_exceeded: "This turn reached its analysis limit. Narrow the question and try again.",
    worker_lease_expired: "The worker stopped before this turn finished. The result was not reused.",
  };
  return code && messages[code] ? messages[code] : "The assistant could not complete this turn. Your saved board is available; try a new turn or inspect the evidence.";
}
