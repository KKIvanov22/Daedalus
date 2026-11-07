"""Owned PostgreSQL document proofs; never materializes full page/PDF bodies."""
import json

from fastapi import HTTPException
from sqlalchemy import func, literal, select, union_all

from server.models import DatasheetParsedPage
from .document_sources import DocumentReceipt
from .parse_job_store import ParseJobStore
from .spec_binding import SpecBindingError, TextWindowProof
from .spec_models import BoundSource


class SqlSpecSourceResolver:
    def __init__(self, db, user_id, project_id):
        self.db, self.user_id, self.project_id = db, user_id, project_id
        self.parses = ParseJobStore(db)
        self._resolved = set()

    def resolve(self, source):
        document = self.parses.documents.owned(source.document_id, self.user_id)
        job = self.parses.owned(source.parse_id, self.user_id)
        if document.project_id != self.project_id or job.project_id != self.project_id or job.document_id != document.document_id:
            raise HTTPException(404, "Source not found for this project")
        if document.status != "completed" or job.status != "completed" or document.storage_error not in {None, "document_storage_unavailable"}:
            raise SpecBindingError("spec_retained_source_required")
        receipt = DocumentReceipt.model_validate(document.receipt)
        if receipt.sha256 != document.sha256 or receipt.size_bytes != document.size_bytes or job.pdf_sha256 != document.sha256 or job.pdf_size_bytes != document.size_bytes:
            raise SpecBindingError("spec_source_identity_mismatch")
        if source.pdf_sha256 != document.sha256:
            raise SpecBindingError("spec_source_identity_mismatch")
        bound = BoundSource.model_validate_json(json.dumps({"document_id": str(document.document_id), "parse_id": str(job.parse_id), "receipt": receipt.model_dump(mode="json", by_alias=True),
            "parser_sha256": job.parser_sha256, "parse_result_sha256": job.result_sha256, "parsed_at": job.summary["parsed_at"], "document_pages": job.summary["document_pages"]}))
        self._resolved.add((source.document_id, source.parse_id, source.pdf_sha256))
        return bound

    def text_windows(self, source, locations):
        if (source.document_id, source.parse_id, source.pdf_sha256) not in self._resolved:
            raise SpecBindingError("spec_source_not_bound")
        if not locations:
            return []
        if len(locations) > 256:
            raise SpecBindingError("spec_citation_budget_exceeded")
        requests = union_all(*(select(literal(index).label("token"), literal(location.page).label("page"), literal(location.offset).label("offset"), literal(len(location.quote)).label("amount")) for index, location in enumerate(locations))).subquery("citation_windows")
        page = DatasheetParsedPage
        query = select(requests.c.token, page.text_sha256, page.text_chars, func.substr(page.text, requests.c.offset+1, requests.c.amount)).select_from(requests).outerjoin(page, (page.parse_id == source.parse_id) & (page.page == requests.c.page)).order_by(requests.c.token)
        return [TextWindowProof(sha, chars, text) if sha is not None else None for _, sha, chars, text in self.db.execute(query)]
