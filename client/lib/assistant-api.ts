import { browserSessionFetch } from "./session-coordinator";
import { ClientApiError } from "./client-api";
import type { AssistantCapabilities, AssistantEvent, AssistantEvidence, AssistantHistory, AssistantMessage, AssistantSession } from "./assistant-contracts";
import { consumeAssistantEvents } from "./assistant-events";

async function request<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await browserSessionFetch(`/api/assistant${path}`, { method: body === undefined ? "GET" : "POST", headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body), signal });
  const data = await response.json();
  if (!response.ok) throw new ClientApiError(data.error ?? "Unable to complete the assistant request.", response.status, response.headers.get("Retry-After"));
  return data as T;
}

type ScenarioSummary = { scenario_id: string; name: string; component_count: number; trace_count: number };
export const assistantApi = {
  scenarios: async (boardId: string, revision: number) => {
    const scenarios: ScenarioSummary[] = [];
    let cursor: string | null = null;
    do {
      const page: { data: { scenarios: ScenarioSummary[]; next_cursor: string | null } } = await request(`/boards/${boardId}/tools`, { expected_rev: revision, tool: "get_scenarios", limit: 20, cursor });
      scenarios.push(...page.data.scenarios);
      cursor = page.data.next_cursor;
    } while (cursor && scenarios.length < 100);
    return { data: { scenarios } };
  },
  scenario: (boardId: string, revision: number, scenarioId: string) => request<{ inputs: object; input_sha256: string }>(`/boards/${boardId}/scenarios/${scenarioId}?expected_rev=${revision}`),
  saveScenario: (boardId: string, revision: number, inputs: { name: string; description: string; components: object[]; traces: object[] }) => request<{ scenario_id: string; input_sha256: string }>(`/boards/${boardId}/scenarios`, { expected_rev: revision, inputs }),
  capabilities: (signal?: AbortSignal) => request<AssistantCapabilities>("/capabilities", undefined, signal),
  sessions: (boardId: string, signal?: AbortSignal) => request<{ sessions: AssistantSession[] }>(`/boards/${boardId}/sessions`, undefined, signal),
  createSession: (boardId: string, revision: number, consent: boolean, binding?: string) => request<AssistantSession>("/sessions", { board_id: boardId, expected_rev: revision, provider_consent: consent, provider_binding: binding }),
  consent: (sessionId: string, consent: boolean, binding?: string) => request<AssistantSession>(`/sessions/${sessionId}/consent`, { provider_consent: consent, provider_binding: binding }),
  history: (sessionId: string, before?: string, signal?: AbortSignal) => request<AssistantHistory>(`/sessions/${sessionId}${before ? `?before=${encodeURIComponent(before)}` : ""}`, undefined, signal),
  send: (sessionId: string, payload: { client_request_id: string; expected_rev: number; text: string; selected: string[]; viewport_um: [number, number, number, number] | null; tier: "fast" | "standard" | "deep" }) => request<AssistantMessage>(`/sessions/${sessionId}/messages`, payload),
  cancel: (sessionId: string) => request<{ status: string }>(`/sessions/${sessionId}/cancel`, {}),
  evidence: (sessionId: string, messageId: string, callId?: string) => request<{ runs: AssistantEvidence[] }>(`/sessions/${sessionId}/messages/${messageId}/evidence${callId ? `?call_id=${encodeURIComponent(callId)}` : ""}`),
};

export async function streamAssistantEvents(sessionId: string, after: number, onEvent: (event: AssistantEvent) => void, signal: AbortSignal) {
  const response = await browserSessionFetch(`/api/assistant/sessions/${sessionId}/events?after=${after}`, { signal, headers: { Accept: "text/event-stream" } });
  if (!response.ok) throw new ClientApiError("Unable to reconnect to assistant updates.", response.status);
  await consumeAssistantEvents(response, onEvent, signal);
}
