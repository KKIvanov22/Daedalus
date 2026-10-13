export const EDITOR_LIST_PAGE_SIZE = 50;

/** Keep rendered rows bounded while retaining every match through pagination. */
export function pagedResults<T>(items: readonly T[], requestedPage: number, pageSize = EDITOR_LIST_PAGE_SIZE) {
  if (!Number.isSafeInteger(pageSize) || pageSize < 1) throw new Error("Page size must be positive.");
  const pageCount = Math.max(1, Math.ceil(items.length / pageSize));
  const page = Number.isSafeInteger(requestedPage) ? Math.max(0, Math.min(requestedPage, pageCount - 1)) : 0;
  const start = page * pageSize;
  return { items: items.slice(start, start + pageSize), page, pageCount, total: items.length, start };
}
