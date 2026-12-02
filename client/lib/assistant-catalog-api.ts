import { assistantRequest as request } from "./assistant-request";
import { browserSessionFetch } from "./session-coordinator";
import { ClientApiError } from "./client-api";
import { CATALOG_RECORD_MAX_BYTES, verifyCatalogBytes } from "./assistant-catalog-integrity";
import type { CatalogPage, CatalogPart, CatalogHistory, CatalogResponse, CatalogSnapshot, CatalogSource, CatalogTextLocation, WithdrawalIntent, CatalogDraftContent, CatalogReviewCheck, CatalogReviewOptions, CatalogReviewIntent, CatalogLookupRequest, CatalogLookupResult, CatalogSearchRequest, CatalogSearchResult, CatalogComparisonRequest, CatalogComparisonResult, CatalogOptimizationRequest, CatalogOptimizationResult, CatalogSubmissionInput, CatalogSubmission, CatalogSubmissionPage } from "./assistant-catalog-contracts";
import { documentApi } from "./assistant-document-api";
import { parseApi } from "./assistant-parse-api";
import { verifyCatalogSubmission } from "./assistant-catalog-submission-integrity";

export class CatalogPreparationError extends ClientApiError {}

export const catalogApi = {
  submissions: (boardId:string,before?:string,signal?:AbortSignal) => request<CatalogSubmissionPage>(`/boards/${boardId}/catalog/submissions${before?`?${new URLSearchParams({before})}`:""}`,undefined,signal),
  submission: (boardId:string,id:string,signal:AbortSignal) => request<CatalogSubmission>(`/boards/${boardId}/catalog/submissions/${id}`,undefined,signal),
  executeSubmission: (boardId:string,saved:CatalogSubmission,signal:AbortSignal) => request<CatalogResponse>(`/boards/${boardId}/catalog/submissions/${saved.client_request_id}/execute`,{payload_sha256:saved.payload_sha256},signal),
  dismissSubmission: (boardId:string,saved:CatalogSubmission,signal:AbortSignal) => request<{removed:true;recorded_result:CatalogResponse|null}>(`/boards/${boardId}/catalog/submissions/${saved.client_request_id}/dismiss`,{payload_sha256:saved.payload_sha256},signal),
  submit: async (boardId:string,input:CatalogSubmissionInput,signal:AbortSignal,onPrepared:()=>void):Promise<CatalogResponse> => {
    let saved:CatalogSubmission;
    try{saved=await request<CatalogSubmission>(`/boards/${boardId}/catalog/submissions`,input,signal);}
    catch(cause){if(cause instanceof ClientApiError)throw new CatalogPreparationError(cause.message,cause.status,cause.retryAfter);throw cause;}
    await verifyCatalogSubmission(saved,boardId,input.body.client_request_id);
    if(saved.kind!==input.kind)throw new Error("The saved submission has a different catalog command type.");
    if(signal.aborted)throw signal.reason;
    onPrepared();
    try{return saved.result??await catalogApi.executeSubmission(boardId,saved,signal);}
    finally{if(!signal.aborted)onPrepared();}
  },
  compare: (boardId:string, query:CatalogComparisonRequest, signal:AbortSignal) => request<CatalogComparisonResult>(`/boards/${boardId}/catalog/compare`,query,signal),
  optimize: (boardId:string, query:CatalogOptimizationRequest, signal:AbortSignal) => request<CatalogOptimizationResult>(`/boards/${boardId}/catalog/optimize`,query,signal),
  search: (boardId:string, query:CatalogSearchRequest, signal:AbortSignal) => request<CatalogSearchResult>(`/boards/${boardId}/catalog/search`,query,signal),
  lookup: (boardId:string, query:CatalogLookupRequest, signal:AbortSignal) => request<CatalogLookupResult>(`/boards/${boardId}/catalog/lookup`,query,signal),
  options: (boardId: string, signal: AbortSignal) => request<CatalogReviewOptions>(`/boards/${boardId}/catalog/review-options`, undefined, signal),
  check: (boardId: string, expected: string | null, content: CatalogDraftContent, signal: AbortSignal) => request<CatalogReviewCheck>(`/boards/${boardId}/catalog/reviews/check`, { expected_revision_id: expected, content }, signal),
  publish: (boardId: string, intent: CatalogReviewIntent, signal: AbortSignal) => request<CatalogResponse>(`/boards/${boardId}/catalog/reviews`, intent, signal),
  list: (boardId: string, state: "all" | "reviewed" | "withdrawn", before?: string, signal?: AbortSignal, identity?:{mpn:string}) => request<CatalogPage>(`/boards/${boardId}/catalog?${new URLSearchParams({ limit: "20", ...(state !== "all" ? { state } : {}), ...(before ? { before } : {}),...(identity?.mpn ? {mpn:identity.mpn} : {}) })}`, undefined, signal),
  part: (id: string, signal?: AbortSignal) => request<CatalogPart>(`/catalog/parts/${id}`, undefined, signal),
  history: (id: string, before?: string, signal?: AbortSignal) => request<CatalogHistory>(`/catalog/parts/${id}/revisions?${new URLSearchParams({ limit: "20", ...(before ? { before } : {}) })}`, undefined, signal),
  withdraw: (id: string, intent: WithdrawalIntent, signal: AbortSignal) => request<CatalogResponse>(`/catalog/parts/${id}/withdraw`, { client_request_id: intent.id, expected_revision_id: intent.revision_id, reason: intent.reason }, signal),
  snapshot: async (partId: string, revisionId: string, signal: AbortSignal): Promise<CatalogSnapshot> => {
    const metadata = await request<CatalogResponse>(`/catalog/parts/${partId}/revisions/${revisionId}`, undefined, signal);
    const size = metadata.revision.record_bytes;
    if (!Number.isSafeInteger(size) || size < 1 || size > CATALOG_RECORD_MAX_BYTES) throw new Error("The review exceeds its supported byte budget.");
    const combined = AbortSignal.any([signal, AbortSignal.timeout(60_000)]);
    const response = await browserSessionFetch(`/api/assistant/catalog/parts/${partId}/revisions/${revisionId}/artifact`, { signal: combined });
    if (!response.ok) {
      const error = await response.json();
      throw new ClientApiError(error.error ?? "Unable to load the saved review.", response.status, response.headers.get("Retry-After"));
    }
    const reader = response.body?.getReader();
    if (!reader) throw new Error("The review response was empty.");
    const bytes = new Uint8Array(size);
    let offset = 0;
    try {
      if (response.headers.get("content-type")?.split(";", 1)[0] !== "application/json") throw new Error("The review response was not JSON.");
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        if (offset+value.length > bytes.length) throw new Error("The review exceeds its saved byte count.");
        bytes.set(value, offset); offset += value.length;
      }
      if (offset !== bytes.length) throw new Error("The review does not match its saved byte count.");
      const record = await verifyCatalogBytes(bytes, metadata.part, metadata.revision, combined);
      if (record.part_id !== partId || record.revision_id !== revisionId) throw new Error("The review does not match the requested snapshot.");
      return { record, bytes, metadata };
    } finally { await reader.cancel().catch(() => undefined); reader.releaseLock(); }
  },
  sourcePdf: async (source: CatalogSource, projectId: string, signal: AbortSignal) => {
    const document = await documentApi.get(source.document_id, signal);
    if (document.document_id !== source.document_id || document.project_id !== projectId || document.sha256 !== source.receipt.sha256 || document.size_bytes !== source.receipt.size_bytes) throw new Error("The source PDF does not match the pinned review.");
    return documentApi.download(document, signal);
  },
  sourceText: async (source: CatalogSource, projectId: string, location: CatalogTextLocation, signal: AbortSignal) => {
    const job = await parseApi.get(source.parse_id, signal);
    if (job.document_id !== source.document_id || job.project_id !== projectId || job.pdf_sha256 !== source.receipt.sha256 || job.parser_sha256 !== source.parser_sha256 || job.result_sha256 !== source.parse_result_sha256 || job.status !== "completed") throw new Error("The extraction does not match the pinned review source.");
    const window = await parseApi.text(job, location.page, location.offset, signal);
    if (window.text_sha256 !== location.text_sha256 || !window.text.startsWith(location.quote)) throw new Error("Source text does not match the pinned citation.");
    return window;
  },
};
