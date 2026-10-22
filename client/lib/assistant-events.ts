import type { AssistantEvent } from "./assistant-contracts";

/** Parse SSE across arbitrary UTF-8 chunk boundaries; ignore heartbeat/comments. */
export async function consumeAssistantEvents(response: Response, onEvent: (event: AssistantEvent) => void, signal?: AbortSignal) {
  if (!response.body) throw new Error("The assistant event stream has no body.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (!signal?.aborted) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer = (buffer + decoder.decode(value, { stream: true })).replaceAll("\r\n", "\n");
      if (buffer.length > 1024 * 1024) throw new Error("Assistant event exceeds the stream limit.");
      let boundary: number;
      while ((boundary = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const data = frame.split("\n").filter(line => line.startsWith("data:")).map(line => line.slice(5).trimStart()).join("\n");
        if (!data) continue;
        const event = JSON.parse(data) as AssistantEvent;
        if (event.type === "board_revision" && event.sequence === 0 && Number.isSafeInteger(event.payload?.rev)) { onEvent(event); continue; }
        if (event.type === "conversation_unavailable" && event.sequence === 0) { onEvent(event); continue; }
        if (Number.isSafeInteger(event.sequence) && event.sequence > 0 && typeof event.type === "string") onEvent(event);
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
