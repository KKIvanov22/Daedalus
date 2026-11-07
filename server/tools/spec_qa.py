"""Explicit QA case compilation against actual retained page text; no catalog seed."""
import hashlib
import copy

from sqlalchemy import select

from server.models import DatasheetParsedPage
from server.assistant.spec_models import ReviewContent, TextLocation


def compile_review_case(db, job, case):
    pages, count = {}, 0

    def location(needle):
        nonlocal count
        count += 1
        assert count <= 256
        if isinstance(needle, str):
            needle = case["locations"][needle]
        preliminary = TextLocation.model_validate({"method": "parsed_text", "text_sha256": "0"*64, "offset": 0, **needle})
        number = preliminary.page
        if number not in pages:
            row = db.execute(select(DatasheetParsedPage.text, DatasheetParsedPage.text_sha256).where(DatasheetParsedPage.parse_id == job.parse_id, DatasheetParsedPage.page == number)).one()
            text, sha = row
            assert len(text) <= 200000 and hashlib.sha256(text.encode()).hexdigest() == sha
            pages[number] = (text, sha)
        text, sha = pages[number]
        assert text.count(preliminary.quote) == 1, "Explicit quote must occur exactly once in the selected source page"
        return {**preliminary.model_dump(), "text_sha256": sha, "offset": text.index(preliminary.quote)}

    def citation(needle):
        return {"document_id": str(job.document_id), "location": location(needle)}

    attributes = [{**attribute, "citations": [citation(item) for item in attribute["citations"]]} for attribute in case["attributes"]]
    values = {"identity": case["identity"], "sources": [{"document_id": str(job.document_id), "parse_id": str(job.parse_id), "pdf_sha256": job.pdf_sha256, "document_revision": case["revision"]["label"], "revision_evidence": [location(item) for item in case["revision"]["evidence"]]}],
        "identity_evidence": [citation(item) for item in case["identity_evidence"]], "attributes": attributes, "missing": case["missing"], "review_note": case["review_note"], "source_reviewed": case["source_reviewed"]}
    content = ReviewContent.model_validate(values)
    return content, len(pages)


def compile_identity_variant(db, job, case, mpn):
    """Explicit alternate MPN; confirm its actual ordering-row proof again.

    No attribute value/condition is inherited for a different part identity.
    """
    alternate = copy.deepcopy(case)
    original = alternate["identity"]["mpn"]
    assert mpn != original
    alternate["identity"]["mpn"] = mpn
    for reference in alternate["identity_evidence"]:
        needle = alternate["locations"][reference] if isinstance(reference, str) else reference
        needle["quote"] = needle["quote"].replace(original, mpn)
    keys = {item["key"] for item in [*alternate["attributes"], *alternate["missing"]]}
    assert 1 <= len(keys) <= 64
    alternate["attributes"] = []
    alternate["missing"] = [{"key": key, "reason": "not_reviewed", "note": "Attribute values were not reviewed for this explicit alternate-identity pagination control."} for key in sorted(keys)]
    alternate["review_note"] = "Explicit alternate-identity pagination QA; only ordering/package identity was reviewed, with no inherited attribute values."
    return compile_review_case(db, job, alternate)
