import { assistantRequest as request } from "./assistant-request";

export type ParseLimits = { document_pages: number; selected_pages: number };
export type ParseIntent = { key: string; id: string; mode: "all" | "selected"; text: string; pages: number[] | null };
export type ParseIntents = Map<string, ParseIntent>;
export type ParseJob = {
  parse_id: string; document_id: string; project_id: string; pdf_sha256: string; pdf_size_bytes: number; parser_sha256: string;
  selection: { pages: number[] | null }; status: "pending" | "running" | "completed" | "failed" | "cancelled"; cancel_requested: boolean;
  attempts: number; error_code: string | null; created_at: string; started_at: string | null; finished_at: string | null;
  stored_bytes: number; result_sha256: string | null; event_sequence: number;
  summary: { text_schema?: "datasheet_text/1"; status?: "extracted" | "text_unavailable"; parsed_at?: string; document_pages?: number; selected_pages?: number[]; pypdf_version?: string; normalization?: string; ocr_performed?: false; layout_reconstructed?: false };
};
export type ParsedPage = { page: number; text_sha256: string; text_bytes: number; text_chars: number; removed_controls: number; status: "extracted" | "no_text" };
export type PageWindow = ParsedPage & { parse_id: string; pdf_sha256: string; interpretation: "unverified_source_text"; text: string; offset: number; next_offset: number | null; complete: boolean; window_sha256: string };
export type ParseHistory = { parses: ParseJob[]; next_cursor: string | null; limits: ParseLimits };
export type ParseEvent = { sequence: number; type: string; payload: Record<string, unknown>; created_at: string };
export const parseActive = (job: ParseJob) => job.status === "pending" || job.status === "running";

export const parseApi = {
  list: (documentId: string, before?: string, signal?: AbortSignal) => request<ParseHistory>(`/documents/${documentId}/parses?${new URLSearchParams({ limit: "20", ...(before ? { before } : {}) })}`, undefined, signal),
  create: (documentId: string, pages: number[] | null, id: string, signal?: AbortSignal) => request<ParseJob>(`/documents/${documentId}/parses`, { pages, client_request_id: id }, signal),
  get: (id: string, signal?: AbortSignal) => request<ParseJob>(`/document-parses/${id}`, undefined, signal),
  cancel: (id: string, signal?: AbortSignal) => request<ParseJob>(`/document-parses/${id}/cancel`, {}, signal),
  events: (id: string, after = 0, signal?: AbortSignal) => request<{ events: ParseEvent[]; complete: boolean }>(`/document-parses/${id}/events?after=${after}&limit=50`, undefined, signal),
  pages: (id: string, after = 0, signal?: AbortSignal) => request<{ pages: ParsedPage[]; next_after: number | null }>(`/document-parses/${id}/pages?after=${after}&limit=20`, undefined, signal),
  text: async (job: ParseJob, page: number, offset: number, signal: AbortSignal) => {
    const window = await request<PageWindow>(`/document-parses/${job.parse_id}/pages/${page}?offset=${offset}&limit=8000`, undefined, signal);
    const sha = [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(window.text)))].map(value => value.toString(16).padStart(2, "0")).join("");
    signal.throwIfAborted();
    if (window.parse_id !== job.parse_id || window.pdf_sha256 !== job.pdf_sha256 || window.page !== page || window.offset !== offset || sha !== window.window_sha256 || offset === 0 && window.complete && sha !== window.text_sha256) throw new Error("Page text does not match its saved extraction identity.");
    return window;
  },
};
