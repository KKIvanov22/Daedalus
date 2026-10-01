/** Serializes writes to the same board's IndexedDB draft without blocking other boards. */
export function createDraftMutationQueue() {
  const pending = new Map<string, Promise<void>>();
  return (boardId: string, action: () => Promise<void>): Promise<void> => {
    const previous = pending.get(boardId) ?? Promise.resolve();
    const next = previous.catch(() => undefined).then(action);
    pending.set(boardId, next);
    const cleanup = () => { if (pending.get(boardId) === next) pending.delete(boardId); };
    void next.then(cleanup, cleanup);
    return next;
  };
}
