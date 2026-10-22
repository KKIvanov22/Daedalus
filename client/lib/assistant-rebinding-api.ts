import { assistantRequest as request } from "./assistant-request";
import type { CreatedScenario, ScenarioSummary } from "./assistant-analysis-contracts";

export type HistoricalScenario = ScenarioSummary & { revision: number };
export type RebindingPreview = { source_scenario_id: string; source_rev: number; target_rev: number; name: string; input_sha256: string; review_sha256: string; can_rebind: boolean; issues: string[]; total_changes: number; changes: { entity_type: string; id: string; label: string; field: string; before: unknown; after: unknown }[]; complete: boolean; next_cursor: string | null; review_token: string | null; limitations: string[] };
export type RebindingRecord = { rebinding_id: string; source_scenario_id: string; source_rev: number; target_rev: number; input_sha256: string; review_sha256: string; review_version: string; created_at: string };
export type ReboundScenario = CreatedScenario & { rebinding_id: string; source_scenario_id: string; review_sha256: string };
const query = (values: Record<string, string | number | undefined>) => { const params = new URLSearchParams(); for (const [key, value] of Object.entries(values)) if (value !== undefined) params.set(key, String(value)); return params.toString(); };
export const rebindingApi = {
  scenarios: (boardId: string, rev?: number, cursor?: string, signal?: AbortSignal) => request<{ scenarios: HistoricalScenario[]; complete: boolean; next_cursor: string | null; board_current_revision: number }>(`/boards/${boardId}/scenarios?${query({ rev, cursor })}`, undefined, signal),
  preview: (boardId: string, sourceId: string, revision: number, cursor?: string) => request<RebindingPreview>(`/boards/${boardId}/scenarios/${sourceId}/rebind/preview`, { expected_rev: revision, cursor: cursor ?? null }),
  confirm: (boardId: string, sourceId: string, revision: number, token: string) => request<ReboundScenario>(`/boards/${boardId}/scenarios/${sourceId}/rebind`, { expected_rev: revision, review_token: token, acknowledge: true }),
  history: (boardId: string, scenarioId: string, cursor?: string, signal?: AbortSignal) => request<{ records: RebindingRecord[]; complete: boolean; next_cursor: string | null }>(`/boards/${boardId}/scenarios/${scenarioId}/rebindings?${query({ cursor })}`, undefined, signal),
};
