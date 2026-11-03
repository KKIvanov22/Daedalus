"""Authenticated project library retrieval, audit and integrity-checked downloads."""
import hashlib
from threading import BoundedSemaphore
from typing import Annotated
import uuid

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, tuple_, update

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.document_config import DocumentSettings, WAKE_QUEUE, configured_sources
from server.assistant.document_store import CreateDocumentRequest, DocumentStore, document_payload
from server.models import DatasheetEvent, DatasheetJob
from server.services.object_storage import ObjectNotFoundError, ObjectReadBudgetError, ObjectStorageError, S3ObjectStorage
from server.services.rate_limit_service import RateLimitExceeded
from server.services.redis_client import get_redis_client

router = APIRouter(prefix="/assistant", tags=["datasheets"])
config, sources = DocumentSettings.from_environment(), configured_sources()
download_slots = BoundedSemaphore(config.download_concurrency)


def rate(limiter, user_id, *, write=False):
    try:
        limiter.check(namespace="documents:write" if write else "documents:read", subject=str(user_id), limit=config.write_rate_limit if write else config.read_rate_limit, window_seconds=60)
    except RateLimitExceeded as error:
        raise HTTPException(429, "Document request limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error


def store(db):
    return DocumentStore(db, config, sources)


@router.get("/boards/{board_id}/document-sources")
def document_sources(board_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    project = store(db).board_project(board_id, user.user_id)
    return {"project_id": str(project.project_id), "ready": bool(sources), "sources": [{**source.model_dump(mode="json"), "policy_sha256": source.digest()} for source in sources.values()], "max_document_bytes": config.limits.document_bytes, "verification_status": "unparsed"}


@router.post("/boards/{board_id}/documents", status_code=202)
def create_document(board_id: uuid.UUID, body: CreateDocumentRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id, write=True)
    job = store(db).create(board_id, user.user_id, body)
    if job.status == "pending":
        try:
            redis = get_redis_client()
            redis.lpush(WAKE_QUEUE, str(job.document_id)); redis.ltrim(WAKE_QUEUE, 0, 999)
        except Exception:
            pass
    return document_payload(job)


@router.get("/boards/{board_id}/documents")
def list_documents(board_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, before: uuid.UUID | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20):
    rate(limiter, user.user_id)
    project = store(db).board_project(board_id, user.user_id)
    query = select(DatasheetJob).where(DatasheetJob.project_id == project.project_id, DatasheetJob.owner_user_id == user.user_id)
    if before:
        pivot = db.scalar(query.where(DatasheetJob.document_id == before))
        if pivot is None:
            raise HTTPException(404, "Document cursor not found for this project")
        query = query.where(tuple_(DatasheetJob.created_at, DatasheetJob.document_id) < (pivot.created_at, pivot.document_id))
    rows = list(db.scalars(query.order_by(DatasheetJob.created_at.desc(), DatasheetJob.document_id.desc()).limit(limit+1)))
    return {"documents": [document_payload(row, details=False) for row in rows[:limit]], "next_cursor": str(rows[limit-1].document_id) if len(rows) > limit else None}


@router.get("/documents/{document_id}")
def get_document(document_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    return document_payload(store(db).owned(document_id, user.user_id))


@router.post("/documents/{document_id}/cancel")
def cancel_document(document_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id, write=True)
    return document_payload(store(db).cancel(document_id, user.user_id))


@router.get("/documents/{document_id}/events")
def document_events(document_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, after: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 50):
    rate(limiter, user.user_id)
    store(db).owned(document_id, user.user_id)
    rows = list(db.scalars(select(DatasheetEvent).where(DatasheetEvent.document_id == document_id, DatasheetEvent.sequence > after).order_by(DatasheetEvent.sequence).limit(limit+1)))
    return {"events": [{"sequence": row.sequence, "type": row.event_type, "payload": row.payload, "created_at": row.created_at.isoformat()} for row in rows[:limit]], "complete": len(rows) <= limit}


class DocumentStreamResponse(StreamingResponse):
    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            download_slots.release()


def read_document_bytes(db, job, storage=None):
    if job.status != "completed":
        raise HTTPException(409, "Document retrieval has not completed")
    if job.storage_error not in {None, "document_storage_unavailable"}:
        raise HTTPException(410, "The retained PDF is unavailable; its receipt remains available")
    document_id, sha, size, key, content = job.document_id, job.sha256, job.size_bytes, job.object_key, job.pending_payload
    if size > config.limits.document_bytes:
        raise HTTPException(413, "Historical document exceeds the configured read budget")
    db.rollback()
    error = None
    if content is None:
        try:
            content = (storage or S3ObjectStorage()).get(key=key, max_bytes=size)
        except ObjectNotFoundError:
            error = "document_missing"
        except ObjectReadBudgetError:
            error = "document_integrity_failed"
        except (ObjectStorageError, RuntimeError) as cause:
            raise HTTPException(503, "Document storage is temporarily unavailable", headers={"Retry-After": "5"}) from cause
    if error is None and (len(content) != size or hashlib.sha256(content).hexdigest() != sha or not content.startswith(b"%PDF-")):
        error = "document_integrity_failed"
    if error is not None:
        db.execute(update(DatasheetJob).where(DatasheetJob.document_id == document_id, DatasheetJob.sha256 == sha).values(storage_status="failed", storage_error=error))
        db.commit()
        raise HTTPException(410 if error == "document_missing" else 409, "The retained PDF is missing or failed its integrity check")
    return content, sha


@router.get("/documents/{document_id}/artifact")
def document_artifact(document_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    job = store(db).owned(document_id, user.user_id)
    if not download_slots.acquire(blocking=False):
        raise HTTPException(429, "Document readers are busy", headers={"Retry-After": "1"})
    try:
        body, sha = read_document_bytes(db, job)
        return DocumentStreamResponse((body[index:index+65536] for index in range(0, len(body), 65536)), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="datasheet-{document_id}.pdf"', "Content-Length": str(len(body)), "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "ETag": '"'+sha+'"'})
    except BaseException:
        download_slots.release()
        raise
