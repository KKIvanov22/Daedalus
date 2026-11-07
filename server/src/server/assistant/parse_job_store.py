"""Parent-first locked parse admission, attempt fencing and atomic page output."""
from datetime import timedelta
import hashlib
import uuid

from fastapi import HTTPException
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert

from server.models import DatasheetJob, DatasheetParseDailyUsage, DatasheetParseEvent, DatasheetParseJob, DatasheetParsedPage, Project
from .document_parse import validate_result
from .document_parse_models import ParseLimits, ParseSelection, parser_digest
from .document_sources import DocumentError
from .document_store import DocumentStore, digest, now
from .parse_job_config import ParseJobSettings

ACTIVE = ("pending", "running")


class CreateParseRequest(ParseSelection):
    client_request_id: uuid.UUID


def parse_payload(job):
    return {"parse_id": str(job.parse_id), "document_id": str(job.document_id), "project_id": str(job.project_id), "pdf_sha256": job.pdf_sha256,
            "pdf_size_bytes": job.pdf_size_bytes, "parser_sha256": job.parser_sha256, "selection": job.selection, "status": job.status,
            "cancel_requested": job.cancel_requested, "attempts": job.attempts, "error_code": job.error_code,
            "created_at": job.created_at.isoformat(), "started_at": job.started_at.isoformat() if job.started_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None, "stored_bytes": job.stored_bytes,
            "result_sha256": job.result_sha256, "summary": job.summary, "event_sequence": job.event_sequence}


class ParseJobStore:
    def __init__(self, db, config=None):
        self.db, self.config = db, config or ParseJobSettings.from_environment()
        self.documents = DocumentStore(db)

    def owned(self, parse_id, user_id):
        job = self.db.scalar(select(DatasheetParseJob).join(Project, Project.project_id == DatasheetParseJob.project_id).join(DatasheetJob, DatasheetJob.document_id == DatasheetParseJob.document_id).where(DatasheetParseJob.parse_id == parse_id, DatasheetParseJob.owner_user_id == user_id, Project.owner_user_id == user_id, DatasheetJob.owner_user_id == user_id))
        if job is None:
            raise HTTPException(404, "Parse not found")
        return job

    def _lock(self, parse_id, *, skip=False):
        meta = self.db.execute(select(DatasheetParseJob.owner_user_id, DatasheetParseJob.project_id, DatasheetParseJob.document_id).where(DatasheetParseJob.parse_id == parse_id)).first()
        if meta is None or not self.documents._parents(meta.owner_user_id, meta.project_id, skip=skip):
            return None
        if self.db.scalar(select(DatasheetJob.document_id).where(DatasheetJob.document_id == meta.document_id).with_for_update(skip_locked=skip)) is None:
            return None
        return self.db.scalar(select(DatasheetParseJob).where(DatasheetParseJob.parse_id == parse_id).with_for_update(skip_locked=skip).execution_options(populate_existing=True))

    def publish(self, job, kind, payload):
        job.event_sequence += 1
        self.db.add(DatasheetParseEvent(parse_id=job.parse_id, sequence=job.event_sequence, event_type=kind, payload=payload))

    def source(self, job):
        doc = self.documents.owned(job.document_id, job.owner_user_id)
        if doc.project_id != job.project_id or doc.status != "completed" or doc.sha256 != job.pdf_sha256 or doc.size_bytes != job.pdf_size_bytes:
            raise DocumentError("parse_document_changed")
        return doc

    def effective_limits(self, job):
        saved = ParseLimits.model_validate(job.limits)
        return ParseLimits(**{key: min(value, self.config.limits.model_dump()[key]) for key, value in saved.model_dump().items()})

    def create(self, document_id, user_id, body):
        doc = self.documents.owned(document_id, user_id)
        if not self.documents._parents(user_id, doc.project_id):
            raise HTTPException(404, "Project not found")
        self.db.refresh(doc)
        self.documents.owned(document_id, user_id)
        request_hash = digest({"document_id": str(document_id), **body.model_dump(mode="json")})
        existing = self.db.scalar(select(DatasheetParseJob).where(DatasheetParseJob.owner_user_id == user_id, DatasheetParseJob.client_request_id == body.client_request_id))
        if existing is not None:
            self.owned(existing.parse_id, user_id)
            if existing.request_hash != request_hash:
                raise HTTPException(409, "Parse request ID was used for different input")
            return existing
        if doc.status != "completed" or doc.storage_error not in {None, "document_storage_unavailable"}:
            raise HTTPException(409, "A retained completed PDF is required")
        if not doc.sha256 or not 5 <= doc.size_bytes <= self.config.limits.document_bytes:
            raise HTTPException(413, "PDF exceeds the current parse input budget")
        selection = ParseSelection(pages=body.pages)
        if selection.pages is not None and len(selection.pages) > self.config.limits.selected_pages:
            raise HTTPException(422, "Selected pages exceed the configured budget")
        counters = []
        for scope, scope_id, active_cap, daily_cap, storage_cap in (("user", user_id, self.config.user_active_jobs, self.config.user_daily_requests, self.config.user_storage_bytes), ("project", doc.project_id, self.config.project_active_jobs, self.config.project_daily_requests, self.config.project_storage_bytes)):
            predicate = DatasheetParseJob.owner_user_id == scope_id if scope == "user" else DatasheetParseJob.project_id == scope_id
            active = self.db.scalar(select(func.count()).select_from(DatasheetParseJob).where(predicate, DatasheetParseJob.status.in_(ACTIVE)))
            stored = self.db.scalar(select(func.coalesce(func.sum(DatasheetParseJob.reserved_bytes+DatasheetParseJob.stored_bytes), 0)).where(predicate))
            if active >= active_cap or stored+self.config.limits.output_bytes > storage_cap:
                raise HTTPException(429, {"code": "parse_capacity_exceeded", "scope": scope}, headers={"Retry-After": "30"})
            day = now().date()
            self.db.execute(insert(DatasheetParseDailyUsage).values(scope=scope, scope_id=scope_id, day=day, requests=0).on_conflict_do_nothing())
            counter = self.db.scalar(select(DatasheetParseDailyUsage).where(DatasheetParseDailyUsage.scope == scope, DatasheetParseDailyUsage.scope_id == scope_id, DatasheetParseDailyUsage.day == day).with_for_update())
            if counter.requests >= daily_cap:
                raise HTTPException(429, {"code": "parse_daily_request_limit", "scope": scope}, headers={"Retry-After": "3600"})
            counters.append(counter)
        for counter in counters:
            counter.requests += 1
        job = DatasheetParseJob(document_id=document_id, project_id=doc.project_id, owner_user_id=user_id, client_request_id=body.client_request_id, request_hash=request_hash,
                                pdf_sha256=doc.sha256, pdf_size_bytes=doc.size_bytes, parser_sha256=parser_digest(), limits=self.config.limits.model_dump(),
                                selection=selection.model_dump(), read_seconds=self.config.read_seconds, status="pending", reserved_bytes=self.config.limits.output_bytes, summary={}, event_sequence=0)
        self.db.add(job); self.db.flush()
        self.publish(job, "queued", {"pdf_sha256": job.pdf_sha256, "parser_sha256": job.parser_sha256})
        self.db.commit()
        return job

    def terminal(self, job, status, code):
        job.status, job.error_code, job.finished_at, job.lease_expires_at, job.reserved_bytes = status, code, now(), None, 0
        self.publish(job, status, {"attempt": job.attempts, "error_code": code})

    def cancel(self, parse_id, user_id):
        self.owned(parse_id, user_id)
        job = self._lock(parse_id)
        if job is None:
            raise HTTPException(404, "Parse not found")
        self.owned(parse_id, user_id)
        if job.status in ACTIVE and not job.cancel_requested:
            job.cancel_requested = True
            self.publish(job, "cancel_requested", {})
            if job.status == "pending":
                self.terminal(job, "cancelled", "cancelled")
            self.db.commit()
        return job

    def claim(self, parse_id=None):
        query = select(DatasheetParseJob.parse_id).where(DatasheetParseJob.status == "pending")
        if parse_id is not None:
            query = query.where(DatasheetParseJob.parse_id == parse_id)
        for candidate in list(self.db.scalars(query.order_by(DatasheetParseJob.created_at, DatasheetParseJob.parse_id).limit(20))):
            job = self._lock(candidate, skip=True)
            if job is None or job.status != "pending":
                self.db.rollback(); continue
            try:
                self.owned(job.parse_id, job.owner_user_id)
                self.source(job)
                limits = self.effective_limits(job)
                selection = ParseSelection.model_validate(job.selection)
                if job.cancel_requested:
                    raise DocumentError("cancelled")
                if job.parser_sha256 != parser_digest():
                    raise DocumentError("parse_parser_changed")
                if job.pdf_size_bytes > limits.document_bytes:
                    raise DocumentError("parse_input_over_budget")
            except (ValueError, HTTPException, DocumentError) as error:
                code = error.code if isinstance(error, DocumentError) else "parse_invalid_or_unowned_input"
                self.terminal(job, "cancelled" if code == "cancelled" else "failed", code); self.db.commit(); continue
            job.status, job.attempts, job.started_at = "running", job.attempts+1, now()
            seconds = min(job.read_seconds, self.config.read_seconds)
            job.lease_expires_at = now()+timedelta(seconds=seconds+limits.wall_seconds+30)
            self.publish(job, "started", {"attempt": job.attempts, "limits": limits.model_dump()})
            result = {"parse_id": job.parse_id, "document_id": job.document_id, "owner_user_id": job.owner_user_id, "attempt": job.attempts, "limits": limits, "selection": selection, "read_seconds": seconds}
            self.db.commit()
            return result
        return None

    def control(self, parse_id, attempt):
        self.db.execute(text("SET LOCAL statement_timeout = '5000'"))
        job = self.db.scalar(select(DatasheetParseJob).where(DatasheetParseJob.parse_id == parse_id).with_for_update())
        if job is None or job.status != "running" or job.attempts != attempt or job.lease_expires_at is None or job.lease_expires_at <= now():
            raise DocumentError("parse_attempt_superseded")
        self.owned(parse_id, job.owner_user_id)
        self.source(job)
        if job.cancel_requested:
            raise DocumentError("cancelled")
        if job.parser_sha256 != parser_digest():
            raise DocumentError("parse_parser_changed")
        job.lease_expires_at = now()+timedelta(seconds=min(job.read_seconds, self.config.read_seconds)+self.effective_limits(job).wall_seconds+30)
        self.db.commit()

    def input_snapshot(self, parse_id, attempt):
        self.control(parse_id, attempt)
        job = self.db.get(DatasheetParseJob, parse_id)
        doc = self.source(job)
        return {"key": doc.object_key, "size": job.pdf_size_bytes, "sha256": job.pdf_sha256, "body": doc.pending_payload}

    def complete(self, parse_id, attempt, result, body):
        job = self._lock(parse_id)
        if job is None or job.status != "running" or job.attempts != attempt or job.lease_expires_at is None or job.lease_expires_at <= now():
            return False
        try:
            self.owned(parse_id, job.owner_user_id)
            self.source(job)
            if job.cancel_requested:
                raise DocumentError("cancelled")
            if job.parser_sha256 != parser_digest():
                raise DocumentError("parse_parser_changed")
        except (HTTPException, DocumentError) as error:
            code = error.code if isinstance(error, DocumentError) else "parse_ownership_changed"
            self.terminal(job, "cancelled" if code == "cancelled" else "failed", code); self.db.commit(); return False
        raw = result.model_dump_json(by_alias=True).encode()
        limits = self.effective_limits(job)
        record = validate_result(raw, body, limits, ParseSelection.model_validate(job.selection))
        if record.pdf_sha256 != job.pdf_sha256 or record.pdf_size_bytes != job.pdf_size_bytes or len(raw) > min(job.reserved_bytes, limits.output_bytes):
            raise DocumentError("parse_invalid_output")
        for page in record.pages:
            self.db.add(DatasheetParsedPage(parse_id=parse_id, **page.model_dump(), text_chars=len(page.text)))
        job.summary = {**record.model_dump(mode="json", by_alias=True, exclude={"pages", "schema_"}), "text_schema": "datasheet_text/1", "selected_pages": [page.page for page in record.pages]}
        job.stored_bytes, job.result_sha256 = len(raw), hashlib.sha256(raw).hexdigest()
        job.status, job.finished_at, job.reserved_bytes, job.lease_expires_at = "completed", now(), 0, None
        self.publish(job, "completed", {"status": record.status, "selected_pages": len(record.pages), "result_sha256": job.result_sha256})
        self.db.commit()
        return True

    def fail(self, parse_id, attempt, code):
        job = self._lock(parse_id)
        if job is None or job.status != "running" or job.attempts != attempt:
            return False
        if code in {"parse_pdf_missing", "parse_pdf_integrity_failed"}:
            try:
                doc = self.source(job)
                doc.storage_status = "failed"
                doc.storage_error = "document_missing" if code == "parse_pdf_missing" else "document_integrity_failed"
            except (HTTPException, DocumentError):
                pass
        self.terminal(job, "cancelled" if job.cancel_requested or code == "cancelled" else "failed", "cancelled" if job.cancel_requested else code)
        self.db.commit()
        return True

    def recover_expired(self, parse_id=None):
        query = select(DatasheetParseJob.parse_id).where(DatasheetParseJob.status == "running", or_(DatasheetParseJob.lease_expires_at.is_(None), DatasheetParseJob.lease_expires_at <= now()))
        if parse_id is not None:
            query = query.where(DatasheetParseJob.parse_id == parse_id)
        recovered = 0
        for candidate in list(self.db.scalars(query.order_by(DatasheetParseJob.created_at).limit(20))):
            job = self._lock(candidate, skip=True)
            if job is None or job.status != "running" or job.lease_expires_at is not None and job.lease_expires_at > now():
                self.db.rollback(); continue
            self.terminal(job, "cancelled" if job.cancel_requested else "failed", "cancelled" if job.cancel_requested else "parse_worker_lease_expired")
            self.db.commit(); recovered += 1
        return recovered
