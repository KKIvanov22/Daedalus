import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { verifyCatalogBytes, withdrawalReason } from "./assistant-catalog-integrity.ts";
import type { CatalogPart, CatalogRecord, CatalogRevision } from "./assistant-catalog-contracts.ts";

const id = (last: number) => `00000000-0000-0000-0000-${String(last).padStart(12, "0")}`;
function fixture() {
  const record: CatalogRecord = { schema: "component_spec/1", revision_id: id(1), part_id: id(2), project_id: id(3), reviewed_by_user_id: id(4), created_at: "2026-11-08T00:00:00Z", version: 2, previous_revision_id: id(5), previous_sha256: "a".repeat(64), identity: { manufacturer: "Explicit QA control", mpn: "CONTROL", package: "QA-3" }, state: "withdrawn", review: null, withdrawal_reason: "Explicit QA withdrawal.\n\nNo manufacturer claim." };
  const part: CatalogPart = { part_id: record.part_id, project_id: record.project_id, identity: record.identity, identity_sha256: "b".repeat(64), head_revision_id: record.revision_id, head_sha256: "c".repeat(64), state: "withdrawn", version: 2, review_count: 1, stored_bytes: 1000, withdrawal_reserved_bytes: 0, created_at: record.created_at, updated_at: record.created_at };
  const meta: CatalogRevision = { revision_id: record.revision_id, part_id: record.part_id, project_id: record.project_id, reviewed_by_user_id: record.reviewed_by_user_id, version: record.version, previous_revision_id: record.previous_revision_id, previous_sha256: record.previous_sha256, state: record.state, record_sha256: "", record_bytes: 0, created_at: record.created_at };
  return { record, part, meta };
}
function delivered(value: unknown, metadata: CatalogRevision) {
  const bytes = new Uint8Array(new TextEncoder().encode(JSON.stringify(value)));
  return { bytes, meta: { ...metadata, record_bytes: bytes.length, record_sha256: createHash("sha256").update(bytes).digest("hex") } };
}

test("canonical review delivery binds exact Unicode paragraphs and pinned identity", async () => {
  const { record, part, meta } = fixture(), actual = delivered(record, meta);
  assert.deepEqual(await verifyCatalogBytes(actual.bytes, part, actual.meta), record);
  assert.equal((await verifyCatalogBytes(actual.bytes, part, actual.meta)).withdrawal_reason, record.withdrawal_reason);
});

test("tampered, truncated and oversized review delivery fails before display", async () => {
  const { record, part, meta } = fixture(), actual = delivered(record, meta);
  const corrupted = actual.bytes.slice(); corrupted[0] ^= 1;
  await assert.rejects(verifyCatalogBytes(corrupted, part, actual.meta), /SHA-256/);
  await assert.rejects(verifyCatalogBytes(actual.bytes.slice(1), part, actual.meta), /byte count/);
  await assert.rejects(verifyCatalogBytes(actual.bytes, part, { ...actual.meta, record_bytes: 294913 }), /byte count/);
});

test("matching a delivered checksum cannot substitute another part, owner, version or schema", async () => {
  const { record, part, meta } = fixture();
  for (const update of [{ part_id: id(8) }, { project_id: id(8) }, { reviewed_by_user_id: id(8) }, { version: 3 }, { created_at: "2026-11-08T00:00:00.000001Z" }, { identity: { ...record.identity, mpn: "OTHER" } }, { schema: "component_spec/unknown" }]) {
    const actual = delivered({ ...record, ...update }, meta);
    await assert.rejects(verifyCatalogBytes(actual.bytes, part, actual.meta), /pinned|unsupported/);
  }
  const actual = delivered(record, meta);
  assert.equal((await verifyCatalogBytes(actual.bytes, part, { ...actual.meta, created_at: "2026-11-08T02:00:00+02:00" })).created_at, record.created_at);
});

test("withdrawn bodies cannot retain active claims and aborted verification stays aborted", async () => {
  const { record, part, meta } = fixture(), malformed = delivered({ ...record, review: { forged: true } }, meta);
  await assert.rejects(verifyCatalogBytes(malformed.bytes, part, malformed.meta), /unsupported source/);
  const actual = delivered(record, meta), controller = new AbortController(); controller.abort();
  await assert.rejects(verifyCatalogBytes(actual.bytes, part, actual.meta, controller.signal), { name: "AbortError" });
});

test("review rendering rejects unsupported source provenance without changing rating semantics", async () => {
  const { record, part, meta } = fixture();
  const raw = { ...record, state: "reviewed", withdrawal_reason: null, review: { interpretation: "automatically_verified", units_version: "catalog_units/1", content: {}, sources: [] } };
  const actual = delivered(raw, { ...meta, state: "reviewed" });
  await assert.rejects(verifyCatalogBytes(actual.bytes, { ...part, state: "reviewed" }, actual.meta), /unsupported source/);
});

test("review delivery accepts frozen v1 and extended v2 source records", async () => {
  const { record, part, meta } = fixture(), document=id(10), parse=id(11);
  const location={method:"pdf_visual_review",page:1,section:"Explicit QA source control"};
  const citation={document_id:document,location};
  const receipt={schema:"datasheet_fetch/1",source_id:"explicit_qa",source_policy_sha256:"a".repeat(64),fetcher_sha256:"b".repeat(64),requested_url:"https://example.com/control.pdf",final_url:"https://example.com/control.pdf",redirects:[],fetched_at:"2026-11-08T00:00:00Z",sha256:"c".repeat(64),size_bytes:1024,content_type:"application/pdf",peer_address:"8.8.8.8",status:"unparsed",etag:null,last_modified:null};
  const reference={document_id:document,parse_id:parse,pdf_sha256:receipt.sha256,document_revision:"Explicit QA revision 1",revision_evidence:[location]};
  const source={document_id:document,parse_id:parse,receipt,parser_sha256:"d".repeat(64),parse_result_sha256:"e".repeat(64),parsed_at:"2026-11-08T00:00:00Z",document_pages:1};
  const content={identity:record.identity,source_reviewed:true,review_note:"Explicit schema compatibility fixture; no engineering certification.",sources:[reference],identity_evidence:[citation],attributes:[{kind:"quantity",key:"package_length",label:"Explicit package length",rating_kind:"guaranteed",bound:"minimum",value:"1",unit:"in",conditions_status:"not_applicable",conditions:[],citations:[citation]}],missing:[]};
  for(const [units_version,unit] of [["catalog_units/1","mm"],["catalog_units/2","in"]] as const){
    const raw={...record,state:"reviewed",withdrawal_reason:null,review:{content:{...content,attributes:content.attributes.map(item=>({...item,unit}))},sources:[source],interpretation:"human_reviewed_source_claims",units_version}};
    const actual=delivered(raw,{...meta,state:"reviewed"});
    const value=await verifyCatalogBytes(actual.bytes,{...part,state:"reviewed"},actual.meta);
    assert.equal(value.review?.units_version,units_version);
    assert.equal(value.review?.content.attributes[0].kind,"quantity");
  }
});

test("withdrawal reasons preserve paragraphs and count Unicode codepoints", () => {
  assert.equal(withdrawalReason("  e\u0301\n\nExplicit correction.  "), "é\n\nExplicit correction.");
  assert.equal(withdrawalReason("🧪".repeat(4000)), "🧪".repeat(4000));
  for (const invalid of [" ", "a\x00b", "a\u200bb", "\ud800", "🧪".repeat(4001)]) assert.throws(() => withdrawalReason(invalid));
});
