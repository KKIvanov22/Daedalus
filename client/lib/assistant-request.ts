import { browserSessionFetch } from "./session-coordinator";
import { ClientApiError } from "./client-api";

export async function assistantRequest<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const deadline = AbortSignal.timeout(60_000);
  const response = await browserSessionFetch(`/api/assistant${path}`, { method: body === undefined ? "GET" : "POST", headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body), signal: signal ? AbortSignal.any([signal, deadline]) : deadline }).catch(cause => {
    if (deadline.aborted && !signal?.aborted) throw new ClientApiError("The request timed out. Retry the same action to check its saved status.", 504);
    throw cause;
  });
  const data = await response.json();
  if (!response.ok) throw new ClientApiError(data.error ?? "Unable to complete the assistant request.", response.status, response.headers.get("Retry-After"));
  return data as T;
}
