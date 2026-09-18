"""Durable S3 archival of immutable board revisions."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from server.models import PcbBoardArchiveJob, PcbBoardRevision
from server.services.object_storage import ObjectStorage, ObjectStorageError

MAX_ARCHIVE_ATTEMPTS = 8


class PcbArchiveService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def enqueue(self, revision: PcbBoardRevision, source_payload: bytes | None = None) -> PcbBoardArchiveJob:
        job = PcbBoardArchiveJob(board_revision_id=revision.revision_id, source_payload=source_payload)
        self.db.add(job)
        return job

    def process_batch(self, storage: ObjectStorage, limit: int = 25) -> int:
        now = datetime.now(timezone.utc)
        stale_before = now - timedelta(minutes=15)
        jobs = list(self.db.scalars(select(PcbBoardArchiveJob).where(
            PcbBoardArchiveJob.attempts < MAX_ARCHIVE_ATTEMPTS,
            PcbBoardArchiveJob.available_at <= now,
            or_(PcbBoardArchiveJob.status.in_(("pending", "failed")), (PcbBoardArchiveJob.status == "processing") & (PcbBoardArchiveJob.locked_at < stale_before)),
        ).order_by(PcbBoardArchiveJob.available_at).limit(limit).with_for_update(skip_locked=True)))
        for job in jobs:
            job.status, job.locked_at, job.attempts = "processing", now, job.attempts + 1
        self.db.commit()
        for job in jobs:
            self._process(job.job_id, storage)
        return len(jobs)

    def _process(self, job_id, storage: ObjectStorage) -> None:
        job = self.db.get(PcbBoardArchiveJob, job_id)
        if job is None:
            return
        revision = self.db.get(PcbBoardRevision, job.board_revision_id)
        if revision is None:
            return
        try:
            storage.put(key=revision.snapshot_object_key, body=json.dumps(revision.canonical_payload, separators=(",", ":"), sort_keys=True).encode(), content_type="application/json")
            if revision.source_object_key and job.source_payload is not None:
                storage.put(key=revision.source_object_key, body=job.source_payload, content_type="application/x-kicad-pcb")
            revision.archive_status = "archived"
            job.status, job.completed_at, job.last_error = "completed", datetime.now(timezone.utc), None
        except ObjectStorageError as error:
            revision.archive_status = "retrying"
            job.status, job.last_error = "failed", type(error).__name__
            job.available_at = datetime.now(timezone.utc) + timedelta(seconds=min(3600, 5 * (2 ** min(job.attempts, 10))))
        self.db.commit()
