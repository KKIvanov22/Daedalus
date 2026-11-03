import { assistantRequest as request } from "./assistant-request";
import { browserSessionFetch } from "./session-coordinator";
import { ClientApiError } from "./client-api";

export type DocumentSource = { source_id: string; label: string; policy_sha256: string; origins: { host: string; path_prefixes: string[]; query_keys: string[] }[] };
export type DocumentRegistry = { project_id: string; ready: boolean; sources: DocumentSource[]; max_document_bytes: number; verification_status: "unparsed" };
export type DocumentReceipt = { schema: "datasheet_fetch/1"; source_id: string; source_policy_sha256: string; fetcher_sha256: string; requested_url: string; final_url: string; redirects: string[]; fetched_at: string; sha256: string; size_bytes: number; content_type: "application/pdf"; peer_address: string; status: "unparsed"; etag: string | null; last_modified: string | null };
export type DocumentJob = {
  document_id: string; project_id: string; source_id: string; source_policy_sha256: string; url: string;
  status: "pending" | "running" | "completed" | "failed" | "cancelled"; cancel_requested: boolean; attempts: number; error_code: string | null;
  created_at: string; finished_at: string | null; size_bytes: number; sha256: string | null; receipt: DocumentReceipt | Record<string, never>;
  event_sequence: number; storage_status: string; storage_error: string | null; artifact_available: boolean;
};
export type DocumentEvent = { sequence: number; type: string; payload: Record<string, unknown>; created_at: string };
export type DocumentPage = { documents: DocumentJob[]; next_cursor: string | null };
export const documentActive = (job: DocumentJob) => job.status === "pending" || job.status === "running";

export const documentApi = {
  sources: (boardId: string, signal?: AbortSignal) => request<DocumentRegistry>(`/boards/${boardId}/document-sources`, undefined, signal),
  list: (boardId: string, before?: string, signal?: AbortSignal) => request<DocumentPage>(`/boards/${boardId}/documents?${new URLSearchParams({ limit: "20", ...(before ? { before } : {}) })}`, undefined, signal),
  create: (boardId: string, sourceId: string, url: string, requestId: string, signal?: AbortSignal) => request<DocumentJob>(`/boards/${boardId}/documents`, { source_id: sourceId, url, client_request_id: requestId }, signal),
  get: (id: string, signal?: AbortSignal) => request<DocumentJob>(`/documents/${id}`, undefined, signal),
  cancel: (id: string, signal?: AbortSignal) => request<DocumentJob>(`/documents/${id}/cancel`, {}, signal),
  events: (id: string, after = 0, signal?: AbortSignal) => request<{ events: DocumentEvent[]; complete: boolean }>(`/documents/${id}/events?after=${after}&limit=50`, undefined, signal),
  download: async (job: DocumentJob, signal: AbortSignal): Promise<Blob> => {
    if (!job.artifact_available || !job.sha256 || !Number.isSafeInteger(job.size_bytes) || job.size_bytes < 5) throw new Error("This document has no available PDF.");
    const combined = AbortSignal.any([signal, AbortSignal.timeout(60_000)]);
    const response = await browserSessionFetch(`/api/assistant/documents/${job.document_id}/artifact`, { signal: combined });
    if (!response.ok) {
      const data = await response.json();
      throw new ClientApiError(data.error ?? "Unable to download the retained PDF.", response.status, response.headers.get("Retry-After"));
    }
    const reader = response.body?.getReader();
    if (!reader) throw new Error("The PDF response was empty.");
    const bytes = new Uint8Array(job.size_bytes);
    let offset = 0;
    try {
      if (response.headers.get("content-type") !== "application/pdf") throw new Error("The document response was not a PDF.");
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (offset + value.length > bytes.length) throw new Error("The PDF exceeds its recorded size.");
        bytes.set(value, offset); offset += value.length;
      }
      const sha = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(value => value.toString(16).padStart(2, "0")).join("");
      if (offset !== bytes.length || sha !== job.sha256 || new TextDecoder().decode(bytes.subarray(0, 5)) !== "%PDF-") throw new Error("The PDF does not match its saved retrieval receipt.");
      combined.throwIfAborted();
      return new Blob([bytes], { type: "application/pdf" });
    } finally { await reader.cancel().catch(() => undefined); reader.releaseLock(); }
  },
};
