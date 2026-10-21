import { assistantRequest as request } from "./assistant-request";
import { browserSessionFetch } from "./session-coordinator";
import { ClientApiError } from "./client-api";
import type { AnalysisEvent, AnalysisJob, AnalysisRun, WaveformQuery, WaveformWindow } from "./assistant-analysis-contracts";

export const analysisApi = {
  list: (boardId: string, options: { before?: string; rev?: number; signal?: AbortSignal } = {}) => {
    const query = new URLSearchParams({ limit: "20" });
    if (options.before) query.set("before", options.before);
    if (options.rev !== undefined) query.set("rev", String(options.rev));
    return request<{ jobs: AnalysisJob[]; next_cursor: string | null }>(`/boards/${boardId}/analyses?${query}`, undefined, options.signal);
  },
  create: (boardId: string, revision: number, scenarioId: string, run: AnalysisRun, requestId: string) => request<AnalysisJob>(`/boards/${boardId}/analyses`, { client_request_id: requestId, expected_rev: revision, scenario_id: scenarioId, run }),
  get: (jobId: string, signal?: AbortSignal) => request<AnalysisJob>(`/analyses/${jobId}`, undefined, signal),
  cancel: (jobId: string) => request<AnalysisJob>(`/analyses/${jobId}/cancel`, {}),
  events: (jobId: string, after = 0, signal?: AbortSignal) => request<{ events: AnalysisEvent[]; complete: boolean }>(`/analyses/${jobId}/events?after=${after}&limit=50`, undefined, signal),
  window: (jobId: string, query: WaveformQuery, signal?: AbortSignal) => request<WaveformWindow>(`/analyses/${jobId}/window`, query, signal),
  download: async (jobId: string, signal?: AbortSignal) => {
    const response = await browserSessionFetch(`/api/assistant/analyses/${jobId}/artifact`, { signal });
    if (!response.ok) {
      const data = await response.json();
      throw new ClientApiError(data.error ?? "Unable to download the analysis artifact.", response.status, response.headers.get("Retry-After"));
    }
    return response.blob();
  },
};
