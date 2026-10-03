export type AutoSaveIssue = { category?: string; severity: string };

export function draftKey(revisionId: string, operationIds: string[]): string {
  return JSON.stringify([revisionId, operationIds]);
}

export function hasCommitBlockingIssues(issues: AutoSaveIssue[]): boolean {
  return issues.some(issue =>
    (issue.category === "parse" || issue.category === "structural") &&
    (issue.severity === "error" || issue.severity === "fatal"),
  );
}

export function isPermanentSaveFailure(status: number): boolean {
  return status >= 400 && status < 500 && ![408, 409, 425, 429].includes(status);
}

export function autoSaveRetryDelayMs(failures: number, retryAfter?: string | null, now = Date.now()): number {
  const exponential = Math.min(60_000, 2_000 * 2 ** Math.min(Math.max(failures - 1, 0), 5));
  if (!retryAfter) return exponential;
  const seconds = Number(retryAfter);
  const retryAt = Number.isFinite(seconds) ? now + seconds * 1_000 : Date.parse(retryAfter);
  if (!Number.isFinite(retryAt)) return exponential;
  return Math.max(exponential, Math.min(2_147_000_000, Math.max(0, retryAt - now)));
}
