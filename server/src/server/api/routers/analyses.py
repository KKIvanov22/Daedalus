"""Authenticated revision-bound analysis jobs and bounded result views."""
from threading import BoundedSemaphore, Lock
from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import Field, model_validator
from sqlalchemy import select, tuple_, update

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.analysis_artifacts import artifact_window, decode_artifact
from server.assistant.analysis_config import AnalysisSettings
from server.assistant.analysis_store import AnalysisStore, CreateAnalysisRequest, WAKE_QUEUE, artifact_usable, job_payload
from server.assistant.dcp import DcpModel
from server.models import AnalysisArtifact, AnalysisEvent, AnalysisJob, PcbBoard, PcbBoardRevision, Project
from server.services.object_storage import ObjectNotFoundError, ObjectReadBudgetError, ObjectStorageError, S3ObjectStorage
from server.services.rate_limit_service import RateLimitExceeded
from server.services.redis_client import get_redis_client

router = APIRouter(prefix="/assistant", tags=["analysis"])
config = AnalysisSettings.from_environment()
artifact_slots = BoundedSemaphore(config.artifact_read_concurrency)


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
    query = select(AnalysisJob, PcbBoardRevision.revision, usable).join(PcbBoardRevision, PcbBoardRevision.revision_id == AnalysisJob.board_revision_id).where(PcbBoardRevision.board_id == board_id, AnalysisJob.owner_user_id == user.user_id)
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


def artifact_bytes(db, job):
    artifact = db.get(AnalysisArtifact, job.artifact_id) if job.artifact_id else None
    if artifact is None:
        raise HTTPException(410, "Full analysis artifact is unavailable")
    if artifact.board_revision_id != job.board_revision_id:
        raise HTTPException(409, "Analysis artifact revision mismatch")
    metadata = {"sha256": artifact.sha256, "uncompressed_bytes": artifact.uncompressed_bytes, "max_bytes": config.artifact_max_bytes}
    expected_binding = {"board_revision_id": str(job.board_revision_id), "input_sha256": job.input_sha256, "scenario_id": str(job.scenario_id)}
    content, key, artifact_id, expected_size = artifact.pending_payload, artifact.object_key, artifact.artifact_id, artifact.size_bytes
    if max(expected_size, artifact.uncompressed_bytes) > config.artifact_max_bytes:
        raise HTTPException(413, "Historical artifact exceeds the configured read budget")
    db.rollback()  # Release the read connection before remote storage/decoding.
    if content is None:
        try:
            content = S3ObjectStorage().get(key=key, max_bytes=expected_size)
        except ObjectNotFoundError as error:
            db.execute(update(AnalysisArtifact).where(AnalysisArtifact.artifact_id == artifact_id, AnalysisArtifact.pending_payload.is_(None)).values(storage_status="failed", last_error="artifact_missing"))
            db.commit()
            raise HTTPException(410, "Full analysis artifact is missing; rerun the analysis to regenerate it") from error
        except ObjectReadBudgetError as error:
            db.execute(update(AnalysisArtifact).where(AnalysisArtifact.artifact_id == artifact_id).values(storage_status="failed", last_error="artifact_integrity_failed"))
            db.commit()
            raise HTTPException(409, "Analysis artifact integrity check failed") from error
        except (ObjectStorageError, RuntimeError) as error:
            raise HTTPException(503, "Analysis artifact storage is temporarily unavailable", headers={"Retry-After": "5"}) from error
    try:
        if len(content) != expected_size:
            raise ValueError("Artifact length mismatch")
        document = decode_artifact(content, **metadata)
        if document.get("binding") != expected_binding:
            raise ValueError("Artifact binding mismatch")
    except ValueError as error:
        db.execute(update(AnalysisArtifact).where(AnalysisArtifact.artifact_id == artifact_id).values(storage_status="failed", last_error="artifact_integrity_failed"))
        db.commit()
        raise HTTPException(409, "Analysis artifact integrity check failed") from error
    return content, document


class WaveformRequest(DcpModel):
    signal_id: Annotated[str, Field(min_length=1, max_length=255)]
    start: Annotated[float, Field(strict=True)]
    stop: Annotated[float, Field(strict=True)]
    max_points: Annotated[int, Field(strict=True, ge=4, le=10000)] = 500
    representation: Literal["real", "imaginary", "magnitude", "phase_degrees"] = "real"

    @model_validator(mode="after")
    def increasing_window(self):
        if self.start > self.stop:
            raise ValueError("Window start must precede stop")
        return self


@router.post("/analyses/{job_id}/window")
def get_window(job_id: uuid.UUID, body: WaveformRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    job = AnalysisStore(db, config).owned(job_id, user.user_id)
    if job.status != "completed":
        raise HTTPException(409, "Analysis is not completed")
    if not artifact_slots.acquire(blocking=False):
        raise HTTPException(429, "Analysis artifact readers are busy", headers={"Retry-After": "1"})
    try:
        _, document = artifact_bytes(db, job)
        try:
            result = artifact_window(document, selected_signal=body.signal_id, start=body.start, stop=body.stop, max_points=body.max_points, representation=body.representation)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return {"job_id": str(job_id), **result}
    finally:
        artifact_slots.release()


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
