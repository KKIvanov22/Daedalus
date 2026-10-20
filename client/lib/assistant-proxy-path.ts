const uuid = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
const reads = [new RegExp(`^sessions/${uuid}$`), new RegExp(`^sessions/${uuid}/events$`), new RegExp(`^sessions/${uuid}/messages/${uuid}/evidence$`), new RegExp(`^boards/${uuid}/sessions$`), new RegExp(`^boards/${uuid}/scenarios/${uuid}$`), /^capabilities$/];
const writes = [/^sessions$/, new RegExp(`^sessions/${uuid}/(?:messages|cancel|consent)$`), new RegExp(`^boards/${uuid}/(?:context|tools|scenarios)$`)];

/** Closed gateway: browsers cannot turn this route into an arbitrary backend proxy. */
export function assistantProxyPath(parts: string[], method: string, search: URLSearchParams): string | null {
  const path = parts.join("/");
  const allowed = method === "GET" ? reads : method === "POST" ? writes : [];
  if (!allowed.some(pattern => pattern.test(path))) return null;
  const query = new URLSearchParams();
  for (const key of ["after", "before", "limit", "call_id", "expected_rev"]) {
    const value = search.get(key);
    if (value !== null) query.set(key, value);
  }
  const suffix = query.toString();
  return `/assistant/${path}${suffix ? `?${suffix}` : ""}`;
}
