import type { PcbOperation } from "../lib/contracts";

export type CommitAttempt = {
  id: string;
  baseRevisionId: string;
  operations: PcbOperation[];
};

/** Never change the payload or base revision of a commit whose outcome is unknown. */
export function createOrReuseCommitAttempt(
  unresolved: CommitAttempt | null,
  baseRevisionId: string,
  operations: PcbOperation[],
  newId: () => string,
): CommitAttempt {
  return unresolved ?? { id: newId(), baseRevisionId, operations: [...operations] };
}

export function targetOperations(pending: readonly PcbOperation[], targetIds: ReadonlySet<string>): PcbOperation[] {
  return pending.filter(operation => targetIds.has(operation.operation_id));
}

export function pendingAfterCommit(pending: readonly PcbOperation[], attempt: CommitAttempt): PcbOperation[] {
  const savedIds = new Set(attempt.operations.map(operation => operation.operation_id));
  return pending.filter(operation => !savedIds.has(operation.operation_id));
}
