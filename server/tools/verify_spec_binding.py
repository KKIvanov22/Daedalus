"""Read-only actual owned PDF/page binding; never creates catalog authority.

An explicit case supplies source claims/needles. This tool only locates exact
unique quotes and validates the bound source contract against existing QA data.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import uuid

from fastapi import HTTPException
from sqlalchemy import event, select

from server.database import SessionLocal, engine
from server.models import DatasheetParseJob, User
from server.assistant.spec_binding import bind_review, SpecBindingError
from server.assistant.spec_models import ReviewContent
from server.assistant.spec_source_resolver import SqlSpecSourceResolver
from spec_qa import compile_review_case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parse-id", required=True, type=uuid.UUID)
    parser.add_argument("--case", required=True, type=Path)
    args = parser.parse_args()
    if args.case.stat().st_size > 131072:
        raise ValueError("Case exceeds its byte budget")
    case = json.loads(args.case.read_bytes())
    statements = []

    def observe(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", observe)
    try:
        with SessionLocal() as db:
            job = db.get(DatasheetParseJob, args.parse_id)
            assert job is not None and job.status == "completed"
            owner = db.get(User, job.owner_user_id)
            assert owner.username.startswith("parse_qa_"), "Use an explicitly created parse QA account, not another user's source"
            content, page_reads = compile_review_case(db, job, case)
            values = content.model_dump(mode="json")

            def bind(value=content, user_id=job.owner_user_id, project_id=job.project_id):
                return bind_review(value, SqlSpecSourceResolver(db, user_id, project_id))

            before = len(statements)
            bound = bind()
            binding_queries = statements[before:]
            assert sum("citation_windows" in sql for sql in binding_queries) == 1
            assert "UNION ALL" in next(sql for sql in binding_queries if "citation_windows" in sql)
            # Mutate only input proof delivery; persisted PDF, pages and owner
            # records remain unchanged throughout every negative control.
            for field, replacement, expected in [("pdf", "0"*64, "spec_source_identity_mismatch"), ("quote", "SOURCE_BINDING_MISMATCH_QA", "spec_citation_text_mismatch"), ("text_hash", "0"*64, "spec_citation_text_mismatch"), ("page", bound.sources[0].document_pages+1, "spec_citation_page_not_found")]:
                changed = copy.deepcopy(values)
                if field == "pdf":
                    changed["sources"][0]["pdf_sha256"] = replacement
                else:
                    key = {"quote": "quote", "text_hash": "text_sha256", "page": "page"}[field]
                    changed["identity_evidence"][0]["location"][key] = replacement
                try:
                    bind(ReviewContent.model_validate(changed))
                except SpecBindingError as error:
                    assert error.code == expected
                else:
                    raise AssertionError("Source-binding fault was accepted")
            for user_id, project_id in [(uuid.uuid4(), job.project_id), (job.owner_user_id, uuid.uuid4())]:
                try:
                    bind(user_id=user_id, project_id=project_id)
                except HTTPException as error:
                    assert error.status_code == 404
                else:
                    raise AssertionError("Foreign source scope was accepted")
            assert all(sql.lstrip().upper().startswith("SELECT") for sql in statements), "Verifier must remain read-only"
            print(json.dumps({"verification": "passed", "project_id": str(job.project_id), "document_id": str(job.document_id), "parse_id": str(job.parse_id), "pdf_sha256": job.pdf_sha256,
                "binding_sha256": hashlib.sha256(bound.model_dump_json(by_alias=True).encode()).hexdigest(), "identity_sha256": content.identity.digest(), "citations": len(content.citations()), "unique_page_reads": page_reads,
                "citation_batch_queries": 1, "database_writes": False, "catalog_record_created": False, "inference_used": False}, indent=2))
    finally:
        event.remove(engine, "before_cursor_execute", observe)


if __name__ == "__main__":
    main()
