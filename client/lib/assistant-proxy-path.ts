const uuid = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
const reads = [new RegExp(`^boards/${uuid}/transactions$`), new RegExp(`^transactions/${uuid}(?:/(?:audit|post-checks|spice))?$`), new RegExp(`^boards/${uuid}/proposals$`), new RegExp(`^proposals/${uuid}(?:/artifact|/base|/spice|/changes(?:/[0-9]{1,7})?)?$`), new RegExp(`^boards/${uuid}/catalog/submissions(?:/${uuid})?$`), new RegExp(`^boards/${uuid}/catalog/review-options$`), new RegExp(`^sessions/${uuid}(?:/retention)?$`), new RegExp(`^sessions/${uuid}/events$`), new RegExp(`^sessions/${uuid}/messages/${uuid}/evidence$`), new RegExp(`^boards/${uuid}/sessions$`), new RegExp(`^boards/${uuid}/scenarios(?:/${uuid}(?:/rebindings)?)?$`), new RegExp(`^boards/${uuid}/(?:analyses|documents|document-sources|catalog)$`), new RegExp(`^analyses/${uuid}(?:/(?:events|artifact))?$`), new RegExp(`^documents/${uuid}(?:/(?:events|artifact|parses))?$`), new RegExp(`^document-parses/${uuid}(?:/(?:events|pages(?:/(?:[1-9][0-9]{0,3}|10000))?))?$`), new RegExp(`^catalog/parts/${uuid}(?:/revisions(?:/${uuid}(?:/artifact)?)?)?$`), /^capabilities$/];
const writes = [new RegExp(`^transactions/${uuid}/undo-proposals$`), new RegExp(`^boards/${uuid}/proposals$`), new RegExp(`^proposals/${uuid}/(?:dismiss|approve|commit|revoke-approval|spice)$`), new RegExp(`^proposals/${uuid}/spice/${uuid}/cancel$`), new RegExp(`^boards/${uuid}/catalog/submissions(?:/${uuid}/(?:execute|dismiss))?$`), /^sessions$/, new RegExp(`^sessions/${uuid}/(?:messages|cancel|consent|retention|delete)$`), new RegExp(`^boards/${uuid}/(?:context|tools|scenarios|analyses|documents)$`), new RegExp(`^boards/${uuid}/catalog/(?:reviews(?:/check)?|lookup|search|compare|optimize)$`), new RegExp(`^catalog/parts/${uuid}/withdraw$`), new RegExp(`^boards/${uuid}/scenarios/${uuid}/rebind(?:/preview)?$`), new RegExp(`^analyses/${uuid}/(?:cancel|window)$`), new RegExp(`^documents/${uuid}/(?:cancel|parses)$`), new RegExp(`^document-parses/${uuid}/cancel$`)];

export function assistantArtifact(parts: string[]): { contentType: string; filename: string } | null {
  const path = parts.join("/");
  if (new RegExp(`^analyses/${uuid}/artifact$`).test(path)) return { contentType: "application/gzip", filename: `analysis-${parts[1]}.json.gz` };
  if (new RegExp(`^documents/${uuid}/artifact$`).test(path)) return { contentType: "application/pdf", filename: `datasheet-${parts[1]}.pdf` };
  if (new RegExp(`^catalog/parts/${uuid}/revisions/${uuid}/artifact$`).test(path)) return { contentType: "application/json", filename: `component-spec-${parts[4]}.json` };
  if (new RegExp(`^proposals/${uuid}/base$`).test(path)) return { contentType: "application/json", filename: `edit-base-${parts[1]}.json` };
  if (new RegExp(`^proposals/${uuid}/artifact$`).test(path)) return { contentType: "application/json", filename: `edit-proposal-${parts[1]}.json` };
  if (new RegExp(`^transactions/${uuid}/audit$`).test(path)) return { contentType: "application/json", filename: `edit-audit-${parts[1]}.json` };
  if (new RegExp(`^transactions/${uuid}/post-checks$`).test(path)) return { contentType: "application/json", filename: `edit-post-checks-${parts[1]}.json` };
  return null;
}

/** Large explicit model sets have a separate budget; chat/read bodies stay small. */
export function assistantRequestBodyLimit(parts: string[]): number {
  return new RegExp(`^boards/${uuid}/scenarios$`).test(parts.join("/")) ? 8 * 1024 * 1024 : 128 * 1024;
}

export function assistantEventStream(parts: string[]): boolean {
  return new RegExp(`^sessions/${uuid}/events$`).test(parts.join("/"));
}

/** Closed gateway: browsers cannot turn this route into an arbitrary backend proxy. */
export function assistantProxyPath(parts: string[], method: string, search: URLSearchParams): string | null {
  const path = parts.join("/");
  const allowed = method === "GET" ? reads : method === "POST" ? writes : [];
  if (!allowed.some(pattern => pattern.test(path))) return null;
  const query = new URLSearchParams();
  for (const key of ["after", "before", "limit", "call_id", "expected_rev", "rev", "cursor", "offset", "state"]) {
    const value = search.get(key);
    if (value !== null) query.set(key, value);
  }
  if(new RegExp(`^boards/${uuid}/catalog$`).test(path) && search.has("mpn")) query.set("mpn",search.get("mpn")!);
  const suffix = query.toString();
  return `/assistant/${path}${suffix ? `?${suffix}` : ""}`;
}
