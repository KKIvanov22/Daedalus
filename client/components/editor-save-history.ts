/** A submitted command needs an inverse until React history reflects its server outcome. */
export function needsCommittedUndo(
  committed: boolean | undefined,
  forward: readonly { operation_id: string }[] | undefined,
  submittedOperationIds: ReadonlySet<string> | null,
): boolean {
  return Boolean(committed || (submittedOperationIds && forward?.some(operation => submittedOperationIds.has(operation.operation_id))));
}

/** A partially saved undo step already needs a compensating server operation. */
export function hasCommittedForward(
  forward: readonly { operation_id: string }[] | undefined,
  savedIds: ReadonlySet<string>,
): boolean {
  return Boolean(forward?.some(operation => savedIds.has(operation.operation_id)));
}
