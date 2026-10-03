/** A submitted command needs an inverse until React history reflects its server outcome. */
export function needsCommittedUndo(
  committed: boolean | undefined,
  forward: readonly { operation_id: string }[] | undefined,
  submittedOperationIds: ReadonlySet<string> | null,
): boolean {
  return Boolean(committed || (submittedOperationIds && forward?.length && forward.every(operation => submittedOperationIds.has(operation.operation_id))));
}
