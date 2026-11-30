"""Durable cleanup job creation and worker execution for object storage."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from server.models import ProjectFile, StorageCleanupJob
from server.services.object_storage import ObjectStorage, ObjectStorageError

MAX_CLEANUP_ATTEMPTS = 8


class StorageCleanupService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def enqueue_object(self, *, object_key: str, file_id: uuid.UUID | None = None) -> StorageCleanupJob:
        job = StorageCleanupJob(target_type="object", target_key=object_key, file_id=file_id)
        self.db.add(job)
        return job

    def enqueue_prefix(self, *, prefix: str) -> StorageCleanupJob:
        job = StorageCleanupJob(target_type="prefix", target_key=prefix)
        self.db.add(job)
        return job

    def claim_batch(self, limit: int = 25) -> list[StorageCleanupJob]:
        now = datetime.now(timezone.utc)
        stale_before = now - timedelta(minutes=15)
        jobs = list(self.db.scalars(
            select(StorageCleanupJob)
            .where(
                StorageCleanupJob.attempts < MAX_CLEANUP_ATTEMPTS,
                StorageCleanupJob.available_at <= now,
                or_(StorageCleanupJob.status.in_(("pending", "failed")),
                    (StorageCleanupJob.status == "processing") & (StorageCleanupJob.locked_at < stale_before)),
            )
            .order_by(StorageCleanupJob.available_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ))
        for job in jobs:
            job.status = "processing"
            job.locked_at = now
            job.attempts += 1
        self.db.commit()
        return jobs

    def enqueue_expired_pending_uploads(self) -> int:
        """Turn abandoned upload intents into durable cleanup work before they accumulate."""
        # Import settings only in the cleanup-worker path. PCB preview and
        # commit services also depend on this module; importing them in a
        # least-privilege solver must not initialize API authentication
        # configuration or require the API JWT signing secret.
        from server.core.config import settings

        cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.s3_presigned_url_seconds * 2)
        files = list(self.db.scalars(
            select(ProjectFile)
            .where(ProjectFile.status == "pending", ProjectFile.created_at < cutoff)
            .with_for_update(skip_locked=True)
        ))
        for file in files:
            file.status = "delete_pending"
            self.enqueue_object(object_key=file.object_key, file_id=file.file_id)
        self.db.commit()
        return len(files)

    def process_batch(self, storage: ObjectStorage, limit: int = 25) -> int:
        self.enqueue_expired_pending_uploads()
        jobs = self.claim_batch(limit)
        for job in jobs:
            try:
                if job.target_type == "object":
                    storage.delete_object(key=job.target_key)
                else:
                    storage.delete_prefix(prefix=job.target_key)
                self._complete(job)
            except ObjectStorageError as error:
                self._fail(job, error)
        return len(jobs)

    def _complete(self, job: StorageCleanupJob) -> None:
        now = datetime.now(timezone.utc)
        job = self.db.get(StorageCleanupJob, job.job_id)
        if job is None:
            return
        if job.file_id:
            file = self.db.get(ProjectFile, job.file_id)
            if file is not None:
                self.db.delete(file)
        job.status = "completed"
        job.completed_at = now
        job.last_error = None
        self.db.commit()

    def _fail(self, job: StorageCleanupJob, error: Exception) -> None:
        job = self.db.get(StorageCleanupJob, job.job_id)
        if job is None:
            return
        job.status = "failed"
        job.last_error = type(error).__name__
        delay_seconds = min(3600, 5 * (2 ** min(job.attempts, 10)))
        job.available_at = datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
        self.db.commit()
