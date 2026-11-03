"""Retryable private PDF outbox; retrieval workers never receive S3 credentials."""
from datetime import datetime, timedelta, timezone
import hashlib

from sqlalchemy import or_, select

from server.models import DatasheetJob
from .object_storage import ObjectStorageError
from .storage_cleanup_service import StorageCleanupService


class DocumentArchiveService:
    def __init__(self, db):
        self.db = db

    def process_batch(self, storage, limit=4):
        processed = 0
        for _ in range(limit):
            instant = datetime.now(timezone.utc)
            row = self.db.scalar(select(DatasheetJob).where(DatasheetJob.status == "completed", DatasheetJob.pending_payload.is_not(None), DatasheetJob.archive_available_at <= instant,
                                 or_(DatasheetJob.storage_status.in_(("pending", "failed")), (DatasheetJob.storage_status == "processing") & (DatasheetJob.archive_locked_at < instant-timedelta(minutes=15))))
                                 .order_by(DatasheetJob.archive_available_at, DatasheetJob.document_id).with_for_update(skip_locked=True).limit(1))
            if row is None:
                self.db.rollback(); break
            row.storage_status, row.archive_locked_at, row.archive_attempts = "processing", instant, row.archive_attempts+1
            document_id, key, payload, sha, size, attempt = row.document_id, row.object_key, row.pending_payload, row.sha256, row.size_bytes, row.archive_attempts
            self.db.commit()
            error = None
            if len(payload) != size or hashlib.sha256(payload).hexdigest() != sha:
                error = "document_integrity_failed"
            else:
                try:
                    storage.put(key=key, body=payload, content_type="application/pdf")
                except ObjectStorageError:
                    error = "document_storage_unavailable"
            current = self.db.scalar(select(DatasheetJob).where(DatasheetJob.document_id == document_id).with_for_update().execution_options(populate_existing=True))
            if current is None:
                StorageCleanupService(self.db).enqueue_object(object_key=key)
            elif current.archive_locked_at != instant or current.archive_attempts != attempt:
                self.db.rollback(); processed += 1; continue
            elif error:
                current.storage_status, current.storage_error, current.archive_locked_at = "failed", error, None
                current.archive_available_at = datetime.now(timezone.utc)+timedelta(seconds=min(3600, 30*2**min(attempt, 10)))
            else:
                current.storage_status, current.storage_error, current.pending_payload, current.archive_locked_at = "uploaded", None, None, None
            self.db.commit(); processed += 1
        return processed
