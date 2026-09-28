/** Resolve only after the transaction commits, never on request success alone. */
export function committedDraftRequest<T>(transaction: IDBTransaction, action: () => IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    let request: IDBRequest<T>;
    transaction.oncomplete = () => resolve(request.result);
    transaction.onabort = () => reject(transaction.error ?? new Error("Local draft transaction was aborted."));
    transaction.onerror = () => reject(transaction.error ?? new Error("Local draft transaction failed."));
    try {
      request = action();
      request.onerror = () => reject(request.error ?? new Error("Local draft operation failed."));
    } catch (error) {
      // In particular, do not commit a partial multi-request cleanup.
      try { transaction.abort(); } catch { /* Already finished. */ }
      reject(error);
    }
  });
}
