import type { PcbOperation } from "../lib/contracts";
import type { CommitAttempt } from "../lib/pcb-draft";
import { COMMIT_ENVELOPE_BYTES, MAX_COMMIT_BODY_BYTES, MAX_COMMIT_OPERATIONS, MAX_PREVIEW_OPERATIONS } from "../lib/editor-request-limits.ts";

export type { CommitAttempt } from "../lib/pcb-draft";
export { MAX_COMMIT_OPERATIONS, MAX_PREVIEW_OPERATIONS };

/** Never change the payload or base revision of a commit whose outcome is unknown. */
export function createOrReuseCommitAttempt(
  unresolved: CommitAttempt | null,
  baseRevisionId: string,
  operations: PcbOperation[],
  newId: () => string,
): CommitAttempt {
  return unresolved ?? { id: newId(), baseRevisionId, operations: [...operations] };
}

export function targetOperations(pending: readonly PcbOperation[], targetIds: ReadonlySet<string>, limit = Number.POSITIVE_INFINITY, maxPayloadBytes = Number.POSITIVE_INFINITY): PcbOperation[] {
  const selected: PcbOperation[] = [];
  const encoder = new TextEncoder();
  let bytes = 2; // JSON array brackets.
  for (const operation of pending) {
    if (!targetIds.has(operation.operation_id)) continue;
    const operationBytes = encoder.encode(JSON.stringify(operation)).byteLength;
    if (selected.length && bytes + 1 + operationBytes > maxPayloadBytes) break;
    selected.push(operation);
    bytes += (selected.length > 1 ? 1 : 0) + operationBytes;
    if (selected.length === limit) break;
  }
  return selected;
}

export function pendingAfterCommit(pending: readonly PcbOperation[], attempt: CommitAttempt): PcbOperation[] {
  const savedIds = new Set(attempt.operations.map(operation => operation.operation_id));
  return pending.filter(operation => !savedIds.has(operation.operation_id));
}

export function validRecoveredCommitAttempt(
  candidate: unknown,
  pending: readonly PcbOperation[],
  baseRevisionId: string,
): CommitAttempt | null {
  if (!candidate || typeof candidate !== "object") return null;
  const attempt = candidate as Partial<CommitAttempt>;
  if (typeof attempt.id !== "string" || typeof attempt.baseRevisionId !== "string" || attempt.baseRevisionId !== baseRevisionId || !Array.isArray(attempt.operations) || !attempt.operations.length) return null;
  if (attempt.operations.length > pending.length || attempt.operations.length > MAX_COMMIT_OPERATIONS) return null;
  try {
    if (new TextEncoder().encode(JSON.stringify(attempt.operations)).byteLength > MAX_COMMIT_BODY_BYTES - COMMIT_ENVELOPE_BYTES) return null;
    if (!attempt.operations.every((operation, index) => operation && typeof operation.operation_id === "string" && JSON.stringify(pending[index]) === JSON.stringify(operation))) return null;
  } catch {
    return null;
  }
  return attempt as CommitAttempt;
}
