"""Retryable private artifact archival; PostgreSQL staging survives S3 outages."""
from datetime import datetime, timedelta, timezone
import hashlib

from sqlalchemy import or_, select

from server.models import AnalysisArtifact
from .object_storage import ObjectStorageError
from .storage_cleanup_service import StorageCleanupService


class AnalysisArchiveService:
    def __init__(self, db):
        self.db = db

    def process_batch(self, storage, limit=4):
        processed = 0
        for _ in range(limit):
            now = datetime.now(timezone.utc)
            row = self.db.scalar(select(AnalysisArtifact).where(
                AnalysisArtifact.pending_payload.is_not(None), AnalysisArtifact.available_at <= now,
                or_(AnalysisArtifact.storage_status.in_(("pending", "failed")),
                    (AnalysisArtifact.storage_status == "processing") & (AnalysisArtifact.locked_at < now-timedelta(minutes=15)))
            ).order_by(AnalysisArtifact.available_at).with_for_update(skip_locked=True).limit(1))
            if row is None:
                self.db.rollback()
                break
            row.storage_status, row.locked_at, row.attempts = "processing", now, row.attempts+1
            artifact_id, key, payload, sha256, size, attempt = row.artifact_id, row.object_key, row.pending_payload, row.sha256, row.size_bytes, row.attempts
            self.db.commit()
            error = None
            if len(payload) != size or hashlib.sha256(payload).hexdigest() != sha256:
                error = "artifact_integrity_failed"
            else:
                try:
                    storage.put(key=key, body=payload, content_type="application/gzip")
                except ObjectStorageError:
                    error = "artifact_storage_unavailable"
            # Never hold a database transaction open across the storage call.
            # Fence recovery attempts and clean up uploads racing board deletion.
            current = self.db.scalar(select(AnalysisArtifact).where(AnalysisArtifact.artifact_id == artifact_id).with_for_update().execution_options(populate_existing=True))
            if current is None:
                StorageCleanupService(self.db).enqueue_object(object_key=key)
            elif current.locked_at != now or current.attempts != attempt:
                self.db.rollback()
                processed += 1
                continue
            elif error:
                current.storage_status, current.last_error, current.locked_at = "failed", error, None
                current.available_at = datetime.now(timezone.utc)+timedelta(seconds=min(3600, 30*2**min(attempt, 10)))
            else:
                current.storage_status, current.pending_payload, current.last_error, current.locked_at = "uploaded", None, None, None
            self.db.commit()
            processed += 1
        return processed
