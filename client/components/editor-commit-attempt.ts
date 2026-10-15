import type { PcbOperation } from "../lib/contracts";
import type { CommitAttempt } from "../lib/pcb-draft";

export type { CommitAttempt } from "../lib/pcb-draft";

/** Versioned server commit contract; larger drafts are saved in successive revisions. */
export const MAX_COMMIT_OPERATIONS = 1_000;
export const MAX_PREVIEW_OPERATIONS = 10_000;

/** Never change the payload or base revision of a commit whose outcome is unknown. */
export function createOrReuseCommitAttempt(
  unresolved: CommitAttempt | null,
  baseRevisionId: string,
  operations: PcbOperation[],
  newId: () => string,
): CommitAttempt {
  return unresolved ?? { id: newId(), baseRevisionId, operations: [...operations] };
}

export function targetOperations(pending: readonly PcbOperation[], targetIds: ReadonlySet<string>, limit = Number.POSITIVE_INFINITY): PcbOperation[] {
  const selected: PcbOperation[] = [];
  for (const operation of pending) {
    if (!targetIds.has(operation.operation_id)) continue;
    selected.push(operation);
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
    if (!attempt.operations.every((operation, index) => operation && typeof operation.operation_id === "string" && JSON.stringify(pending[index]) === JSON.stringify(operation))) return null;
  } catch {
    return null;
  }
  return attempt as CommitAttempt;
}
