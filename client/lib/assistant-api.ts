import { browserSessionFetch } from "./session-coordinator";
import { ClientApiError } from "./client-api";
import type { AssistantCapabilities, AssistantEvent, AssistantEvidence, AssistantHistory, AssistantMessage, AssistantSession } from "./assistant-contracts";
import { consumeAssistantEvents } from "./assistant-events";
import { assistantRequest as request } from "./assistant-request";
import type { CreatedScenario, OperatingScenarioInput, SavedScenario, ScenarioSummary } from "./assistant-analysis-contracts";

export const assistantApi = {
  scenarios: async (boardId: string, revision: number, signal?: AbortSignal) => {
    const scenarios: ScenarioSummary[] = [];
    let cursor: string | null = null;
    do {
      const page: { data: { scenarios: ScenarioSummary[]; next_cursor: string | null } } = await request(`/boards/${boardId}/tools`, { expected_rev: revision, tool: "get_scenarios", limit: 20, cursor }, signal);
      scenarios.push(...page.data.scenarios);
      cursor = page.data.next_cursor;
    } while (cursor && scenarios.length < 100);
    return { data: { scenarios } };
  },
  scenario: (boardId: string, revision: number, scenarioId: string, signal?: AbortSignal) => request<SavedScenario>(`/boards/${boardId}/scenarios/${scenarioId}?expected_rev=${revision}`, undefined, signal),
  historicalScenario: (boardId: string, revision: number, scenarioId: string, signal?: AbortSignal) => request<SavedScenario>(`/boards/${boardId}/scenarios/${scenarioId}?rev=${revision}`, undefined, signal),
  saveScenario: (boardId: string, revision: number, inputs: OperatingScenarioInput) => request<CreatedScenario>(`/boards/${boardId}/scenarios`, { expected_rev: revision, inputs }),
  capabilities: (signal?: AbortSignal) => request<AssistantCapabilities>("/capabilities", undefined, signal),
  sessions: (boardId: string, signal?: AbortSignal) => request<{ sessions: AssistantSession[] }>(`/boards/${boardId}/sessions`, undefined, signal),
  createSession: (boardId: string, revision: number, consent: boolean, binding?: string, retentionDays?: number) => request<AssistantSession>("/sessions", { board_id: boardId, expected_rev: revision, provider_consent: consent, provider_binding: binding, retention_days: retentionDays }),
  consent: (sessionId: string, consent: boolean, binding?: string) => request<AssistantSession>(`/sessions/${sessionId}/consent`, { provider_consent: consent, provider_binding: binding }),
  history: (sessionId: string, before?: string, signal?: AbortSignal) => request<AssistantHistory>(`/sessions/${sessionId}${before ? `?before=${encodeURIComponent(before)}` : ""}`, undefined, signal),
  send: (sessionId: string, payload: { client_request_id: string; expected_rev: number; text: string; selected: string[]; viewport_um: [number, number, number, number] | null; tier: "fast" | "standard" | "deep" }) => request<AssistantMessage>(`/sessions/${sessionId}/messages`, payload),
  cancel: (sessionId: string) => request<{ status: string }>(`/sessions/${sessionId}/cancel`, {}),
  retention: (sessionId: string, signal?: AbortSignal) => request<AssistantSession>(`/sessions/${sessionId}/retention`, undefined, signal),
  setRetention: (sessionId: string, days: number) => request<AssistantSession>(`/sessions/${sessionId}/retention`, { days }),
  deleteConversation: (sessionId: string) => request<{ session_id: string; status: "deletion_requested"; deletion_requested_at: string }>(`/sessions/${sessionId}/delete`, { acknowledge: true }),
  evidence: (sessionId: string, messageId: string, callId?: string) => request<{ runs: AssistantEvidence[] }>(`/sessions/${sessionId}/messages/${messageId}/evidence${callId ? `?call_id=${encodeURIComponent(callId)}` : ""}`),
};

export async function streamAssistantEvents(sessionId: string, after: number, onEvent: (event: AssistantEvent) => void, signal: AbortSignal) {
  const response = await browserSessionFetch(`/api/assistant/sessions/${sessionId}/events?after=${after}`, { signal, headers: { Accept: "text/event-stream" } });
  if (!response.ok) throw new ClientApiError("Unable to reconnect to assistant updates.", response.status);
  await consumeAssistantEvents(response, onEvent, signal);
}
