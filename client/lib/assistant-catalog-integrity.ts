import { isCatalogUnitVersion, type CatalogIdentity, type CatalogRecord, type CatalogRevision, type CatalogPart } from "./assistant-catalog-contracts.ts";

export const CATALOG_RECORD_MAX_BYTES = 294912;
const object = (value: unknown): value is Record<string, unknown> => Boolean(value) && typeof value === "object" && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === "string";
const list = (value: unknown, maximum: number): value is unknown[] => Array.isArray(value) && value.length <= maximum;
const integer = (value: unknown, low: number, high: number) => Number.isSafeInteger(value) && Number(value) >= low && Number(value) <= high;
const sha = (value: unknown) => text(value) && /^[0-9a-f]{64}$/.test(value);
const uuid = (value: unknown) => text(value) && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
const sameIdentity = (value: unknown, expected: CatalogIdentity) => object(value) && text(value.manufacturer) && text(value.mpn) && text(value.package) && value.manufacturer === expected.manufacturer && value.mpn === expected.mpn && value.package === expected.package;
function sameTimestamp(left: string, right: string): boolean {
  const split = (value: string) => {
    const match = /^(.*\d{2}:\d{2}:\d{2})(?:\.([0-9]{1,6}))?(Z|[+-][0-9]{2}:[0-9]{2})$/.exec(value);
    return match ? [Date.parse(match[1]+match[3]), Number((match[2] ?? "").padEnd(6, "0"))] : null;
  };
  const a = split(left), b = split(right);
  return Boolean(a && b && Number.isFinite(a[0]) && a[0] === b[0] && a[1] === b[1]);
}

function location(value: unknown): boolean {
  if (!object(value) || !integer(value.page, 1, 10000) || !text(value.section)) return false;
  if (value.method === "pdf_visual_review") return true;
  return value.method === "parsed_text" && sha(value.text_sha256) && integer(value.offset, 0, 200000) && text(value.quote) && value.quote.length > 0 && [...value.quote].length <= 2000;
}

function citation(value: unknown, documents: Set<string>): boolean {
  return object(value) && text(value.document_id) && documents.has(value.document_id) && location(value.location);
}

function claims(value: Record<string, unknown>, identity: CatalogIdentity): boolean {
  if (value.interpretation !== "human_reviewed_source_claims" || !isCatalogUnitVersion(value.units_version) || !list(value.sources, 8) || !value.sources.length || !object(value.content)) return false;
  const content = value.content;
  if (content.source_reviewed !== true || !sameIdentity(content.identity, identity) || !text(content.review_note) || !list(content.sources, 8) || !list(content.identity_evidence, 8) || !content.identity_evidence.length || !list(content.attributes, 64) || !list(content.missing, 64)) return false;
  const documents = new Set<string>();
  for (const source of value.sources) {
    if (!object(source) || !uuid(source.document_id) || !text(source.document_id) || documents.has(source.document_id) || !uuid(source.parse_id) || !sha(source.parser_sha256) || !sha(source.parse_result_sha256) || !text(source.parsed_at) || !integer(source.document_pages, 1, 10000) || !object(source.receipt)) return false;
    const receipt = source.receipt;
    if (receipt.schema !== "datasheet_fetch/1" || receipt.status !== "unparsed" || !sha(receipt.sha256) || !sha(receipt.source_policy_sha256) || !sha(receipt.fetcher_sha256) || !integer(receipt.size_bytes, 5, 32*1024**2) || !text(receipt.source_id) || !text(receipt.final_url) || !text(receipt.requested_url) || !text(receipt.fetched_at)) return false;
    const reference = content.sources.find(item => object(item) && item.document_id === source.document_id);
    if (!object(reference) || reference.parse_id !== source.parse_id || reference.pdf_sha256 !== receipt.sha256 || !text(reference.document_revision) || !list(reference.revision_evidence, 4) || !reference.revision_evidence.length || !reference.revision_evidence.every(location)) return false;
    documents.add(source.document_id);
  }
  if (content.sources.length !== documents.size || !content.identity_evidence.every(item => citation(item, documents))) return false;
  for (const attribute of content.attributes) {
    if (!object(attribute) || !text(attribute.key) || !text(attribute.label) || !text(attribute.value) || !text(attribute.rating_kind) || !["guaranteed", "absolute_maximum", "recommended_operating", "typical", "nominal", "informational"].includes(attribute.rating_kind) || !text(attribute.conditions_status) || !["complete", "partial", "unspecified", "not_applicable"].includes(attribute.conditions_status) || !list(attribute.conditions, 16) || !list(attribute.citations, 8) || !attribute.citations.length || !attribute.citations.every(item => citation(item, documents))) return false;
    if (attribute.kind === "quantity") {
      if (!text(attribute.unit) || !text(attribute.bound) || !["minimum", "maximum", "typical", "nominal", "exact"].includes(attribute.bound)) return false;
    } else if (attribute.kind !== "text" || attribute.rating_kind !== "informational") return false;
    for (const condition of attribute.conditions) {
      if (!object(condition) || !text(condition.key) || !text(condition.value)) return false;
      if (condition.kind === "quantity") { if (!text(condition.unit) || !text(condition.relation) || !["eq", "lt", "le", "gt", "ge"].includes(condition.relation)) return false; }
      else if (condition.kind !== "text") return false;
    }
  }
  return content.missing.every(item => object(item) && text(item.key) && text(item.reason) && ["not_specified", "not_reviewed", "ambiguous", "unreadable", "not_applicable"].includes(item.reason) && text(item.note));
}

export async function verifyCatalogBytes(bytes: Uint8Array<ArrayBuffer>, part: CatalogPart, metadata: CatalogRevision, signal?: AbortSignal): Promise<CatalogRecord> {
  if (!integer(metadata.record_bytes, 1, CATALOG_RECORD_MAX_BYTES) || bytes.length !== metadata.record_bytes) throw new Error("The review does not match its saved byte count.");
  const actual = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(value => value.toString(16).padStart(2, "0")).join("");
  signal?.throwIfAborted();
  if (actual !== metadata.record_sha256) throw new Error("The review does not match its saved SHA-256.");
  let value: unknown;
  try { value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)); }
  catch { throw new Error("The saved review is not valid UTF-8 JSON."); }
  if (!object(value) || value.schema !== "component_spec/1") throw new Error("The review uses an unsupported record schema.");
  if (value.revision_id !== metadata.revision_id || value.part_id !== part.part_id || value.part_id !== metadata.part_id || value.project_id !== part.project_id || value.project_id !== metadata.project_id || value.reviewed_by_user_id !== metadata.reviewed_by_user_id || value.version !== metadata.version || value.state !== metadata.state || value.previous_revision_id !== metadata.previous_revision_id || value.previous_sha256 !== metadata.previous_sha256 || !text(value.created_at) || !sameTimestamp(value.created_at, metadata.created_at) || !sameIdentity(value.identity, part.identity)) throw new Error("The review does not match its pinned part and revision.");
  if (!recordShape(value, part.identity)) throw new Error("The review contains unsupported source or claim data.");
  // The authenticated server validates engineering/source semantics; this
  // decoder checks the delivered version/identity and the shapes we render.
  return value;
}

function recordShape(value: Record<string, unknown>, identity: CatalogIdentity): value is Record<string, unknown> & CatalogRecord {
  if (!uuid(value.revision_id) || !uuid(value.part_id) || !uuid(value.project_id) || !uuid(value.reviewed_by_user_id) || !integer(value.version, 1, 2147483647) || !(value.previous_revision_id === null || uuid(value.previous_revision_id)) || !(value.previous_sha256 === null || sha(value.previous_sha256))) return false;
  return value.state === "reviewed" ? object(value.review) && claims(value.review, identity) && value.withdrawal_reason === null : value.state === "withdrawn" && value.review === null && text(value.withdrawal_reason);
}

export function withdrawalReason(value: string): string {
  const result = value.trim().normalize("NFC");
  if (!result || [...result].length > 4000 || [...result].some(char => /[\p{Cc}\p{Cf}\p{Cs}]/u.test(char) && !["\t", "\n", "\r"].includes(char))) throw new Error("Enter a reason of 1–4,000 characters without hidden control characters.");
  return result;
}
