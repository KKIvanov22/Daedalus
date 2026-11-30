"""Shared, bounded private result reads for HTTP and assistant tools."""
from threading import BoundedSemaphore
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import update

from server.models import AnalysisArtifact
from server.services.object_storage import ObjectNotFoundError, ObjectReadBudgetError, ObjectStorageError, S3ObjectStorage
from .analysis_artifacts import artifact_window, decode_artifact
from .analysis_config import AnalysisSettings
from .dcp import DcpModel

config = AnalysisSettings.from_environment()
artifact_slots = BoundedSemaphore(config.artifact_read_concurrency)


def artifact_bytes(db, job):
    artifact = db.get(AnalysisArtifact, job.artifact_id) if job.artifact_id else None
    if artifact is None:
        raise HTTPException(410, "Full analysis artifact is unavailable")
    if artifact.board_revision_id != job.board_revision_id:
        raise HTTPException(409, "Analysis artifact revision mismatch")
    metadata = {"sha256": artifact.sha256, "uncompressed_bytes": artifact.uncompressed_bytes, "max_bytes": config.artifact_max_bytes}
    expected_binding = {"board_revision_id": str(job.board_revision_id), "input_sha256": job.input_sha256, "scenario_id": str(job.scenario_id)}
    if job.proposal_pair_id is not None:
        expected_binding["target"]={"phase":job.proposal_phase,"snapshot_sha256":job.target_snapshot_sha256,
            "revision_id":str(job.target_revision_id) if job.target_revision_id else None}
        if artifact.proposal_phase!=job.proposal_phase or artifact.target_snapshot_sha256!=job.target_snapshot_sha256 or artifact.target_revision_id!=job.target_revision_id:
            raise HTTPException(409,"Analysis artifact proposal target mismatch")
    elif artifact.proposal_phase is not None or artifact.target_snapshot_sha256 is not None or artifact.target_revision_id is not None:
        raise HTTPException(409,"Analysis artifact target scope mismatch")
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


def read_window(db, job, body: WaveformRequest):
    if job.status != "completed":
        raise HTTPException(409, "Analysis is not completed")
    if not artifact_slots.acquire(blocking=False):
        raise HTTPException(429, "Analysis artifact readers are busy", headers={"Retry-After": "1"})
    try:
        job_id = str(job.job_id)
        _, document = artifact_bytes(db, job)
        try:
            result = artifact_window(document, selected_signal=body.signal_id, start=body.start, stop=body.stop, max_points=body.max_points, representation=body.representation)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return {"job_id": job_id, **result}
    finally:
        artifact_slots.release()
