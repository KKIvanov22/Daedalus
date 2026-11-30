"""Authenticated revision-bound analysis jobs and bounded result views."""
from threading import Lock
from typing import Annotated
import uuid

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, tuple_

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.analysis_config import AnalysisSettings
from server.assistant.analysis_results import WaveformRequest, artifact_bytes, artifact_slots, read_window
from server.assistant.analysis_store import AnalysisStore, CreateAnalysisRequest, WAKE_QUEUE, artifact_usable, job_payload
from server.models import AnalysisArtifact, AnalysisEvent, AnalysisJob, PcbBoard, PcbBoardRevision, Project
from server.services.rate_limit_service import RateLimitExceeded
from server.services.redis_client import get_redis_client

router = APIRouter(prefix="/assistant", tags=["analysis"])
config = AnalysisSettings.from_environment()


class ArtifactStreamResponse(StreamingResponse):
    def __init__(self, *args, release, **kwargs):
        super().__init__(*args, **kwargs)
        self.release_slot = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.release_slot()


def rate(limiter, user_id, *, write=False):
    try:
        limiter.check(namespace="analysis:write" if write else "analysis:read", subject=str(user_id), limit=config.write_rate_limit if write else config.read_rate_limit, window_seconds=60)
    except RateLimitExceeded as error:
        raise HTTPException(429, "Analysis request limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error


def payload(db, job):
    revision = db.get(PcbBoardRevision, job.board_revision_id)
    if revision is None:
        raise HTTPException(404, "Board revision not found")
    result = {"board_id": str(revision.board_id), **job_payload(job, revision.revision)}
    result["artifact_available"] = bool(job.artifact_id and db.scalar(select(AnalysisArtifact.artifact_id).where(AnalysisArtifact.artifact_id == job.artifact_id, artifact_usable())))
    return result


@router.post("/boards/{board_id}/analyses", status_code=202)
def create_analysis(board_id: uuid.UUID, body: CreateAnalysisRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id, write=True)
    job = AnalysisStore(db, config).create(board_id, user.user_id, body)
    if job.status == "pending":
        try:
            redis = get_redis_client()
            redis.lpush(WAKE_QUEUE, str(job.job_id))
            redis.ltrim(WAKE_QUEUE, 0, 999)
        except Exception:
            pass
    return payload(db, job)


@router.get("/boards/{board_id}/analyses")
def list_analyses(board_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, rev: Annotated[int | None, Query(ge=1)] = None, before: uuid.UUID | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    rate(limiter, user.user_id)
    board = db.scalar(select(PcbBoard).join(Project, Project.project_id == PcbBoard.project_id).where(PcbBoard.board_id == board_id, Project.owner_user_id == user.user_id))
    if board is None:
        raise HTTPException(404, "Board not found")
    usable = select(AnalysisArtifact.artifact_id).where(AnalysisArtifact.artifact_id == AnalysisJob.artifact_id, artifact_usable()).exists()
    query = select(AnalysisJob, PcbBoardRevision.revision, usable).join(PcbBoardRevision, PcbBoardRevision.revision_id == AnalysisJob.board_revision_id).where(PcbBoardRevision.board_id == board_id, AnalysisJob.owner_user_id == user.user_id,AnalysisJob.proposal_pair_id.is_(None))
    if rev is not None:
        query = query.where(PcbBoardRevision.revision == rev)
    if before:
        pivot = db.scalar(query.where(AnalysisJob.job_id == before))
        if pivot is None:
            raise HTTPException(404, "Analysis cursor not found for this scope")
        query = query.where(tuple_(AnalysisJob.created_at, AnalysisJob.job_id) < (pivot.created_at, pivot.job_id))
    rows = list(db.execute(query.order_by(AnalysisJob.created_at.desc(), AnalysisJob.job_id.desc()).limit(limit+1)))
    result = []
    for job, revision, available in rows[:limit]:
        item = {"board_id": str(board_id), **job_payload(job, revision), "artifact_available": bool(available)}
        item["signal_count"], item["summary"] = len(item["summary"].get("signals", [])), {}
        result.append(item)
    return {"jobs": result, "next_cursor": str(rows[limit-1][0].job_id) if len(rows) > limit else None}


@router.get("/analyses/{job_id}")
def get_analysis(job_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    return payload(db, AnalysisStore(db, config).owned(job_id, user.user_id))


@router.post("/analyses/{job_id}/cancel")
def cancel_analysis(job_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id, write=True)
    return payload(db, AnalysisStore(db, config).cancel(job_id, user.user_id))


@router.get("/analyses/{job_id}/events")
def analysis_events(job_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, after: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 50):
    rate(limiter, user.user_id)
    AnalysisStore(db, config).owned(job_id, user.user_id)
    rows = list(db.scalars(select(AnalysisEvent).where(AnalysisEvent.job_id == job_id, AnalysisEvent.sequence > after).order_by(AnalysisEvent.sequence).limit(limit+1)))
    return {"events": [{"sequence": row.sequence, "type": row.event_type, "payload": row.payload, "created_at": row.created_at.isoformat()} for row in rows[:limit]], "complete": len(rows) <= limit}


@router.post("/analyses/{job_id}/window")
def get_window(job_id: uuid.UUID, body: WaveformRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    job = AnalysisStore(db, config).owned(job_id, user.user_id)
    return read_window(db, job, body)


@router.get("/analyses/{job_id}/artifact")
def download_artifact(job_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    job = AnalysisStore(db, config).owned(job_id, user.user_id)
    if not artifact_slots.acquire(blocking=False):
        raise HTTPException(429, "Analysis artifact readers are busy", headers={"Retry-After": "1"})
    try:
        content, _ = artifact_bytes(db, job)
    except BaseException:
        artifact_slots.release()
        raise

    released = False
    release_lock = Lock()
    def release():
        nonlocal released
        with release_lock:
            if not released:
                released = True
                artifact_slots.release()

    def chunks():
        try:
            for offset in range(0, len(content), 65536):
                yield content[offset:offset+65536]
        finally:
            release()
    response = ArtifactStreamResponse(chunks(), release=release, media_type="application/gzip", headers={"Content-Disposition": f'attachment; filename="analysis-{job_id}.json.gz"', "Cache-Control": "no-store", "Content-Length": str(len(content))})
    # Also cover a response discarded before ASGI iteration begins.
    import weakref
    weakref.finalize(response, release)
    return response
