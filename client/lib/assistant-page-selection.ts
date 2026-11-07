export function pageSelection(text: string, limits: { document_pages: number; selected_pages: number }): number[] {
  if (!text.trim() || text.length > 4096 || !Number.isSafeInteger(limits.document_pages) || !Number.isSafeInteger(limits.selected_pages) || limits.document_pages < 1 || limits.selected_pages < 1) throw new Error("Enter page numbers or ranges within the configured limits.");
  const pages = new Set<number>();
  for (const token of text.split(",").map(value => value.trim())) {
    if (!/^\d{1,5}(?:\s*-\s*\d{1,5})?$/.test(token)) throw new Error("Use comma-separated page numbers or ranges, for example 1, 3-5.");
    const [start, end = start] = token.split("-").map(value => Number(value.trim()));
    if (start < 1 || end < start || end > limits.document_pages || end-start+1 > limits.selected_pages-pages.size) throw new Error("The page selection exceeds the configured limits or has reversed bounds.");
    for (let page = start; page <= end; page++) {
      if (pages.has(page)) throw new Error("Page selections must not overlap.");
      pages.add(page);
    }
  }
  return [...pages].sort((a, b) => a-b);
}
