"""Owned retrieval jobs, parent-first locks, bounded reservations and fencing."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Annotated
import uuid

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert

from server.models import DatasheetDailyUsage, DatasheetEvent, DatasheetJob, PcbBoard, Project, User
from .dcp import DcpModel
from .document_config import DocumentSettings, configured_sources
from .document_sources import DocumentError, DocumentLimits, DocumentReceipt, DocumentSource, fetcher_digest, public_address

ACTIVE = ("pending", "running")


def now():
    return datetime.now(timezone.utc)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


class CreateDocumentRequest(DcpModel):
    client_request_id: uuid.UUID
    source_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
    url: Annotated[str, Field(min_length=1, max_length=2048)]


def document_payload(job, *, details=True):
    return {"document_id": str(job.document_id), "project_id": str(job.project_id), "source_id": job.source_id, "source_policy_sha256": job.source_policy_sha256,
            "url": job.url, "status": job.status, "cancel_requested": job.cancel_requested, "attempts": job.attempts, "error_code": job.error_code,
            "created_at": job.created_at.isoformat(), "finished_at": job.finished_at.isoformat() if job.finished_at else None,
            "size_bytes": job.size_bytes, "sha256": job.sha256, "receipt": job.receipt if details else {}, "event_sequence": job.event_sequence,
            "storage_status": job.storage_status, "storage_error": job.storage_error,
            "artifact_available": job.status == "completed" and job.storage_error in {None, "document_storage_unavailable"}}


class DocumentStore:
    def __init__(self, db, config=None, sources=None):
        self.db = db
        self.config = config or DocumentSettings.from_environment()
        self.sources = configured_sources() if sources is None else sources

    def board_project(self, board_id, user_id, *, lock=False):
        query = select(Project).join(PcbBoard, PcbBoard.project_id == Project.project_id).where(PcbBoard.board_id == board_id, Project.owner_user_id == user_id)
        if lock:
            query = query.with_for_update(of=PcbBoard).execution_options(populate_existing=True)
        project = self.db.scalar(query)
        if project is None:
            raise HTTPException(404, "Board not found")
        return project

    def owned(self, document_id, user_id):
        job = self.db.scalar(select(DatasheetJob).join(Project, Project.project_id == DatasheetJob.project_id).where(DatasheetJob.document_id == document_id, DatasheetJob.owner_user_id == user_id, Project.owner_user_id == user_id))
        if job is None:
            raise HTTPException(404, "Document not found")
        return job

    def _parents(self, user_id, project_id, *, skip=False):
        # Serialize user-wide admission before project-wide admission. Workers
        # and cancellation use the same order; reads never acquire these locks.
        if self.db.scalar(select(User.user_id).where(User.user_id == user_id).with_for_update(skip_locked=skip)) is None:
            return False
        return self.db.scalar(select(Project.project_id).where(Project.project_id == project_id).with_for_update(skip_locked=skip)) is not None

    def _lock(self, document_id, *, skip=False):
        meta = self.db.execute(select(DatasheetJob.owner_user_id, DatasheetJob.project_id).where(DatasheetJob.document_id == document_id)).first()
        if meta is None or not self._parents(meta.owner_user_id, meta.project_id, skip=skip):
            return None
        return self.db.scalar(select(DatasheetJob).where(DatasheetJob.document_id == document_id).with_for_update(skip_locked=skip).execution_options(populate_existing=True))

    def publish(self, job, kind, payload):
        job.event_sequence += 1
        self.db.add(DatasheetEvent(document_id=job.document_id, sequence=job.event_sequence, event_type=kind, payload=payload))

    def create(self, board_id, user_id, body):
        project = self.board_project(board_id, user_id)
        project_id = project.project_id
        request_hash = digest({"project_id": str(project_id), **body.model_dump(mode="json")})
        if not self._parents(user_id, project_id):
            raise HTTPException(404, "Project not found")
        self.db.refresh(project)
        if project.owner_user_id != user_id:
            raise HTTPException(404, "Project not found")
        existing = self.db.scalar(select(DatasheetJob).where(DatasheetJob.owner_user_id == user_id, DatasheetJob.client_request_id == body.client_request_id))
        if existing is not None:
            self.owned(existing.document_id, user_id)
            if existing.request_hash != request_hash:
                raise HTTPException(409, "Document request ID was already used for different input")
            return existing
        source = self.sources.get(body.source_id)
        if source is None:
            raise HTTPException(422, {"code": "document_source_not_configured"})
        try:
            url = source.authorize(body.url)
        except DocumentError as error:
            raise HTTPException(422, {"code": error.code}) from error
        request_size = len(json.dumps({"source": source.model_dump(mode="json"), "url": url, "limits": self.config.limits.model_dump()}, ensure_ascii=True).encode())
        if request_size > 16384:
            raise HTTPException(422, {"code": "document_request_exceeded"})
        counters = []
        for scope, scope_id, active_cap, request_cap, storage_cap in (("user", user_id, self.config.user_active_jobs, self.config.user_daily_requests, self.config.user_storage_bytes), ("project", project_id, self.config.project_active_jobs, self.config.project_daily_requests, self.config.project_storage_bytes)):
            predicate = DatasheetJob.owner_user_id == scope_id if scope == "user" else DatasheetJob.project_id == scope_id
            active = self.db.scalar(select(func.count()).select_from(DatasheetJob).where(predicate, DatasheetJob.status.in_(ACTIVE)))
            used = self.db.scalar(select(func.coalesce(func.sum(DatasheetJob.reserved_bytes+DatasheetJob.size_bytes), 0)).where(predicate))
            if active >= active_cap or used+self.config.limits.document_bytes > storage_cap:
                raise HTTPException(429, {"code": "document_capacity_exceeded", "scope": scope}, headers={"Retry-After": "30"})
            day = now().date()
            self.db.execute(insert(DatasheetDailyUsage).values(scope=scope, scope_id=scope_id, day=day, requests=0).on_conflict_do_nothing())
            counter = self.db.scalar(select(DatasheetDailyUsage).where(DatasheetDailyUsage.scope == scope, DatasheetDailyUsage.scope_id == scope_id, DatasheetDailyUsage.day == day).with_for_update())
            if counter.requests >= request_cap:
                raise HTTPException(429, {"code": "document_daily_request_limit", "scope": scope}, headers={"Retry-After": "3600"})
            counters.append(counter)
        for counter in counters:
            counter.requests += 1
        job = DatasheetJob(project_id=project_id, owner_user_id=user_id, client_request_id=body.client_request_id, request_hash=request_hash,
                           source_id=source.source_id, source_snapshot=source.model_dump(mode="json"), source_policy_sha256=source.digest(), url=url,
                           limits=self.config.limits.model_dump(), status="pending", reserved_bytes=self.config.limits.document_bytes, receipt={}, event_sequence=0)
        self.db.add(job); self.db.flush()
        self.publish(job, "queued", {"source_id": job.source_id, "source_policy_sha256": job.source_policy_sha256})
        self.db.commit()
        return job

    def terminal(self, job, status, code):
        job.status, job.error_code, job.finished_at, job.lease_expires_at, job.reserved_bytes = status, code, now(), None, 0
        self.publish(job, status, {"error_code": code, "attempt": job.attempts})

    def cancel(self, document_id, user_id):
        self.owned(document_id, user_id)
        job = self._lock(document_id)
        if job is None:
            raise HTTPException(404, "Document not found")
        self.owned(document_id, user_id)
        if job.status in ACTIVE and not job.cancel_requested:
            job.cancel_requested = True
            self.publish(job, "cancel_requested", {})
            if job.status == "pending":
                self.terminal(job, "cancelled", "cancelled")
            self.db.commit()
        return job

    def _policy_current(self, job):
        source = self.sources.get(job.source_id)
        return source is not None and source.digest() == job.source_policy_sha256

    def claim(self, document_id=None):
        query = select(DatasheetJob.document_id).where(DatasheetJob.status == "pending")
        if document_id is not None:
            query = query.where(DatasheetJob.document_id == document_id)
        candidates = list(self.db.scalars(query.order_by(DatasheetJob.created_at, DatasheetJob.document_id).limit(20)))
        for document_id in candidates:
            job = self._lock(document_id, skip=True)
            if job is None or job.status != "pending":
                self.db.rollback(); continue
            try:
                self.owned(job.document_id, job.owner_user_id)
            except HTTPException:
                self.terminal(job, "cancelled", "document_ownership_changed"); self.db.commit(); continue
            if job.cancel_requested or not self._policy_current(job):
                self.terminal(job, "cancelled" if job.cancel_requested else "failed", "cancelled" if job.cancel_requested else "document_source_policy_changed")
                self.db.commit(); continue
            try:
                saved_limits = DocumentLimits.model_validate(job.limits)
                source = DocumentSource.model_validate(job.source_snapshot)
                if source.digest() != job.source_policy_sha256:
                    raise ValueError("Source snapshot mismatch")
                source.authorize(job.url)
                limits = DocumentLimits(**{key: min(value, self.config.limits.model_dump()[key]) for key, value in saved_limits.model_dump().items()})
            except (ValueError, DocumentError):
                self.terminal(job, "failed", "document_invalid_saved_input"); self.db.commit(); continue
            job.status, job.attempts, job.started_at = "running", job.attempts+1, now()
            job.lease_expires_at = now()+timedelta(seconds=limits.wall_seconds+30)
            self.publish(job, "started", {"attempt": job.attempts, "limits": limits.model_dump()})
            result = {"document_id": job.document_id, "attempt": job.attempts, "source": source, "url": job.url, "limits": limits}
            self.db.commit()
            return result
        return None

    def control(self, document_id, attempt):
        self.db.execute(text("SET LOCAL statement_timeout = '5000'"))
        job = self.db.scalar(select(DatasheetJob).where(DatasheetJob.document_id == document_id).with_for_update())
        if job is None or job.status != "running" or job.attempts != attempt or job.lease_expires_at is None or job.lease_expires_at <= now():
            raise DocumentError("document_attempt_superseded")
        try:
            self.owned(document_id, job.owner_user_id)
        except HTTPException as error:
            raise DocumentError("document_ownership_changed") from error
        if job.cancel_requested:
            raise DocumentError("cancelled")
        if not self._policy_current(job):
            raise DocumentError("document_source_policy_changed")
        job.lease_expires_at = now()+timedelta(seconds=min(job.limits["wall_seconds"], self.config.limits.wall_seconds)+30)
        self.db.commit()

    def complete(self, document_id, attempt, result):
        job = self._lock(document_id)
        if job is None or job.status != "running" or job.attempts != attempt or job.lease_expires_at is None or job.lease_expires_at <= now():
            return False
        try:
            self.owned(document_id, job.owner_user_id)
        except HTTPException:
            self.terminal(job, "cancelled", "document_ownership_changed"); self.db.commit(); return False
        if job.cancel_requested or not self._policy_current(job):
            self.terminal(job, "cancelled" if job.cancel_requested else "failed", "cancelled" if job.cancel_requested else "document_source_policy_changed")
            self.db.commit(); return False
        receipt = DocumentReceipt.model_validate(result.receipt)
        body = result.body
        source = DocumentSource.model_validate(job.source_snapshot)
        if not body.startswith(b"%PDF-") or len(body) > min(job.reserved_bytes, self.config.limits.document_bytes) or receipt.sha256 != hashlib.sha256(body).hexdigest() or receipt.size_bytes != len(body) or receipt.source_id != job.source_id or receipt.source_policy_sha256 != job.source_policy_sha256 or receipt.requested_url != job.url or receipt.fetcher_sha256 != fetcher_digest():
            raise DocumentError("document_invalid_output")
        source.authorize(receipt.final_url)
        public_address(receipt.peer_address)
        if len(receipt.redirects) > min(job.limits["redirects"], self.config.limits.redirects):
            raise DocumentError("document_invalid_output")
        for redirect in receipt.redirects:
            source.authorize(redirect)
        job.receipt, job.sha256, job.size_bytes, job.pending_payload = receipt.model_dump(mode="json", by_alias=True, exclude_none=True), receipt.sha256, len(body), body
        job.object_key = f"projects/{job.project_id}/datasheets/{job.document_id}/{receipt.sha256}.pdf"
        job.status, job.finished_at, job.lease_expires_at, job.reserved_bytes = "completed", now(), None, 0
        job.archive_available_at = now()
        self.publish(job, "completed", {"sha256": job.sha256, "size_bytes": job.size_bytes, "status": "unparsed"})
        self.db.commit()
        return True

    def fail(self, document_id, attempt, code):
        job = self._lock(document_id)
        if job is None or job.status != "running" or job.attempts != attempt:
            return False
        self.terminal(job, "cancelled" if job.cancel_requested or code == "cancelled" else "failed", "cancelled" if job.cancel_requested else code)
        self.db.commit()
        return True

    def recover_expired(self, document_id=None):
        query = select(DatasheetJob.document_id).where(DatasheetJob.status == "running", or_(DatasheetJob.lease_expires_at.is_(None), DatasheetJob.lease_expires_at <= now()))
        if document_id is not None:
            query = query.where(DatasheetJob.document_id == document_id)
        candidates = list(self.db.scalars(query.order_by(DatasheetJob.created_at).limit(20)))
        recovered = 0
        for document_id in candidates:
            job = self._lock(document_id, skip=True)
            if job is None or job.status != "running" or job.lease_expires_at is not None and job.lease_expires_at > now():
                self.db.rollback(); continue
            self.terminal(job, "cancelled" if job.cancel_requested else "failed", "cancelled" if job.cancel_requested else "document_worker_lease_expired")
            self.db.commit(); recovered += 1
        return recovered
