"""Owned parse jobs and bounded, escaped-by-client page text projections."""
import hashlib
from typing import Annotated
import uuid

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select, tuple_

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.parse_job_config import ParseJobSettings, WAKE_QUEUE
from server.assistant.parse_job_store import CreateParseRequest, ParseJobStore, parse_payload
from server.models import DatasheetParseEvent, DatasheetParseJob, DatasheetParsedPage
from server.services.rate_limit_service import RateLimitExceeded
from server.services.redis_client import get_redis_client

router = APIRouter(prefix="/assistant", tags=["document-parses"])
config = ParseJobSettings.from_environment()


def rate(limiter, user_id, *, write=False):
    try:
        limiter.check(namespace="document-parses:write" if write else "document-parses:read", subject=str(user_id), limit=config.write_rate_limit if write else config.read_rate_limit, window_seconds=60)
    except RateLimitExceeded as error:
        raise HTTPException(429, "Parse request limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error


def page_payload(row):
    return {"page": row.page, "text_sha256": row.text_sha256, "text_bytes": row.text_bytes, "text_chars": row.text_chars, "removed_controls": row.removed_controls, "status": row.status}


@router.post("/documents/{document_id}/parses", status_code=202)
def create_parse(document_id: uuid.UUID, body: CreateParseRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id, write=True)
    job = ParseJobStore(db, config).create(document_id, user.user_id, body)
    if job.status == "pending":
        try:
            redis = get_redis_client()
            redis.lpush(WAKE_QUEUE, str(job.parse_id)); redis.ltrim(WAKE_QUEUE, 0, 999)
        except Exception:
            pass
    return parse_payload(job)


@router.get("/documents/{document_id}/parses")
def list_parses(document_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, before: uuid.UUID | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20):
    rate(limiter, user.user_id)
    store = ParseJobStore(db, config)
    store.documents.owned(document_id, user.user_id)
    query = select(DatasheetParseJob).where(DatasheetParseJob.document_id == document_id, DatasheetParseJob.owner_user_id == user.user_id)
    if before:
        pivot = db.scalar(query.where(DatasheetParseJob.parse_id == before))
        if pivot is None:
            raise HTTPException(404, "Parse cursor not found for this document")
        query = query.where(tuple_(DatasheetParseJob.created_at, DatasheetParseJob.parse_id) < (pivot.created_at, pivot.parse_id))
    rows = list(db.scalars(query.order_by(DatasheetParseJob.created_at.desc(), DatasheetParseJob.parse_id.desc()).limit(limit+1)))
    return {"parses": [parse_payload(row) for row in rows[:limit]], "next_cursor": str(rows[limit-1].parse_id) if len(rows) > limit else None, "limits": config.limits.model_dump()}


@router.get("/document-parses/{parse_id}")
def get_parse(parse_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    return parse_payload(ParseJobStore(db, config).owned(parse_id, user.user_id))


@router.post("/document-parses/{parse_id}/cancel")
def cancel_parse(parse_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id, write=True)
    return parse_payload(ParseJobStore(db, config).cancel(parse_id, user.user_id))


@router.get("/document-parses/{parse_id}/events")
def parse_events(parse_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, after: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 50):
    rate(limiter, user.user_id)
    ParseJobStore(db, config).owned(parse_id, user.user_id)
    rows = list(db.scalars(select(DatasheetParseEvent).where(DatasheetParseEvent.parse_id == parse_id, DatasheetParseEvent.sequence > after).order_by(DatasheetParseEvent.sequence).limit(limit+1)))
    return {"events": [{"sequence": row.sequence, "type": row.event_type, "payload": row.payload, "created_at": row.created_at.isoformat()} for row in rows[:limit]], "complete": len(rows) <= limit}


@router.get("/document-parses/{parse_id}/pages")
def parse_pages(parse_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, after: Annotated[int, Query(ge=0, le=10000)] = 0, limit: Annotated[int, Query(ge=1, le=50)] = 20):
    rate(limiter, user.user_id)
    job = ParseJobStore(db, config).owned(parse_id, user.user_id)
    if job.status != "completed":
        raise HTTPException(409, "Page extraction has not completed")
    rows = list(db.scalars(select(DatasheetParsedPage).where(DatasheetParsedPage.parse_id == parse_id, DatasheetParsedPage.page > after).order_by(DatasheetParsedPage.page).limit(limit+1)))
    return {"pages": [page_payload(row) for row in rows[:limit]], "next_after": rows[limit-1].page if len(rows) > limit else None}


@router.get("/document-parses/{parse_id}/pages/{page}")
def page_text(parse_id: uuid.UUID, page: int, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, offset: Annotated[int, Query(ge=0, le=200000)] = 0, limit: Annotated[int, Query(ge=1, le=16000)] = 8000):
    rate(limiter, user.user_id)
    job = ParseJobStore(db, config).owned(parse_id, user.user_id)
    if job.status != "completed":
        raise HTTPException(409, "Page extraction has not completed")
    row = db.scalar(select(DatasheetParsedPage).where(DatasheetParsedPage.parse_id == parse_id, DatasheetParsedPage.page == page))
    if row is None:
        raise HTTPException(404, "Extracted page not found")
    if offset > row.text_chars:
        raise HTTPException(416, "Page text offset exceeds its length")
    chunk = db.scalar(select(func.substr(DatasheetParsedPage.text, offset+1, limit)).where(DatasheetParsedPage.parse_id == parse_id, DatasheetParsedPage.page == page))
    following = offset+len(chunk)
    return {"parse_id": str(parse_id), "pdf_sha256": job.pdf_sha256, "interpretation": "unverified_source_text", **page_payload(row), "text": chunk,
            "offset": offset, "next_offset": following if following < row.text_chars else None, "complete": following >= row.text_chars,
            "window_sha256": hashlib.sha256(chunk.encode()).hexdigest()}
