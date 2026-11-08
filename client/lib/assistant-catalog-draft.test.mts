import assert from "node:assert/strict";
import test from "node:test";
import { newCatalogReview, quoteMatches, removeEvidence, reviewEvidence, reviewIntent, sameEvidence } from "./assistant-catalog-draft.ts";
import type { CatalogCitation } from "./assistant-catalog-contracts.ts";
import type { PageWindow } from "./assistant-parse-api.ts";

test("evidence matching counts page codepoints, preserves exact quotes and bounds ambiguous windows", () => {
  const window = { offset:10, text:"🧪é / 🧪é" } as PageWindow;
  assert.deepEqual(quoteMatches(window,"é"),[11,17]);
  assert.deepEqual(quoteMatches(window,"é"),[]);
  assert.deepEqual(quoteMatches(window," "),[]);
  assert.deepEqual(quoteMatches({ ...window,text:"aaab" },"aa"),[10,11]);
  assert.equal(quoteMatches({ ...window,text:"a".repeat(1000) },"a").length,100);
});
test("evidence deduplicates property ordering and removal clears every authority-bearing reference", () => {
  const a: CatalogCitation = { document_id:"source",location:{ method:"pdf_visual_review",page:1,section:"Explicit QA" } };
  const b: CatalogCitation = { location:{ section:"Explicit QA",page:1,method:"pdf_visual_review" },document_id:"source" };
  assert.equal(sameEvidence(a,b),true);
  const draft = newCatalogReview(); draft.content.source_reviewed = true;
  draft.content.identity_evidence = [a,b];
  draft.content.sources = [{ document_id:"source",parse_id:"parse",pdf_sha256:"a".repeat(64),document_revision:"Explicit QA",revision_evidence:[a.location] }];
  draft.content.attributes = [{ kind:"text",key:"qa",label:"QA",value:"Explicit QA",rating_kind:"informational",conditions_status:"not_applicable",conditions:[],citations:[a] }];
  assert.equal(reviewEvidence(draft.content).length,1);
  const result = removeEvidence(draft.content,b);
  assert.deepEqual(result.identity_evidence,[]); assert.deepEqual(result.sources[0].revision_evidence,[]); assert.deepEqual(result.attributes[0].citations,[]);
  assert.equal(result.source_reviewed,false);
  assert.equal(draft.content.identity_evidence.length,2);
});
test("review intents freeze exact input, require acknowledgement and include the whole UTF-8 request budget", () => {
  const draft = newCatalogReview();
  assert.throws(() => reviewIntent(draft,"id"),/Confirm/);
  draft.content.source_reviewed = true; draft.content.review_note = "Explicit QA";
  const intent = reviewIntent(draft,"request");
  draft.content.review_note = "Changed QA";
  assert.equal(intent.content.review_note,"Explicit QA"); assert.equal(intent.expected_revision_id,null);
  draft.content.review_note = "🧪".repeat(33000);
  assert.throws(() => reviewIntent(draft,"request"),/128 KiB/);
});
