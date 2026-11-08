import type { CatalogCitation, CatalogDraftContent, CatalogReviewIntent, CatalogReviewSeed, CatalogSnapshot } from "./assistant-catalog-contracts";
import type { PageWindow } from "./assistant-parse-api";

export function newCatalogReview(): CatalogReviewSeed {
  return { expected_revision_id: null, identityLocked: false, copiedFrom: null, content: { identity: { manufacturer: "", mpn: "", package: "" }, sources: [], identity_evidence: [], attributes: [], missing: [], review_note: "", source_reviewed: false } };
}
export function copyCatalogReview(snapshot: CatalogSnapshot, expected: string): CatalogReviewSeed {
  if (!snapshot.record.review) throw new Error("Choose a reviewed claim body to copy.");
  return { expected_revision_id: expected, identityLocked: true, copiedFrom: snapshot.record.revision_id, content: { ...structuredClone(snapshot.record.review.content), source_reviewed: false } };
}
const evidenceKey = ({ document_id, location }: CatalogCitation) => JSON.stringify([document_id,location.method,location.page,location.section,...(location.method === "parsed_text" ? [location.text_sha256,location.offset,location.quote] : [])]);
export const sameEvidence = (a: CatalogCitation, b: CatalogCitation) => evidenceKey(a) === evidenceKey(b);
export function reviewEvidence(content: CatalogDraftContent): CatalogCitation[] {
  const all = [...content.identity_evidence, ...content.attributes.flatMap(item => item.citations), ...content.sources.flatMap(source => source.revision_evidence.map(location => ({ document_id: source.document_id, location })))];
  return all.filter((item, index) => all.findIndex(other => sameEvidence(item, other)) === index);
}
export function removeEvidence(content: CatalogDraftContent, citation: CatalogCitation): CatalogDraftContent {
  return { ...content, source_reviewed: false, identity_evidence: content.identity_evidence.filter(item => !sameEvidence(item, citation)), attributes: content.attributes.map(item => ({ ...item, citations: item.citations.filter(value => !sameEvidence(value, citation)) })), sources: content.sources.map(source => ({ ...source, revision_evidence: source.revision_evidence.filter(location => !sameEvidence({ document_id: source.document_id, location }, citation)) })) };
}
export function quoteMatches(window: PageWindow, quote: string): number[] {
  if (!quote.trim() || [...quote].length > 2000) return [];
  const matches: number[] = [];
  let from = 0;
  while (from <= window.text.length && matches.length < 100) {
    const index = window.text.indexOf(quote, from);
    if (index < 0) break;
    matches.push(window.offset+[...window.text.slice(0, index)].length); from = index+1;
  }
  return matches;
}
export function reviewIntent(seed: CatalogReviewSeed, id: string): CatalogReviewIntent {
  const intent = { client_request_id: id, expected_revision_id: seed.expected_revision_id, content: structuredClone(seed.content) };
  if (!intent.content.source_reviewed) throw new Error("Confirm your source review before publication.");
  if (new TextEncoder().encode(JSON.stringify(intent)).length > 128*1024) throw new Error("The complete review request exceeds 128 KiB. Reduce its claims or quoted evidence.");
  return intent;
}
