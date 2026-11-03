"""Run due project-file object storage cleanup work once."""

from server.database import SessionLocal
from server.services.object_storage import S3ObjectStorage
from server.services.storage_cleanup_service import StorageCleanupService
from server.services.pcb_archive_service import PcbArchiveService
from server.services.analysis_archive_service import AnalysisArchiveService
from server.services.document_archive_service import DocumentArchiveService


def run() -> None:
    db = SessionLocal()
    try:
        storage = S3ObjectStorage()
        processed = StorageCleanupService(db).process_batch(storage) + PcbArchiveService(db).process_batch(storage) + AnalysisArchiveService(db).process_batch(storage) + DocumentArchiveService(db).process_batch(storage)
        print(f"Processed {processed} storage cleanup job(s)")
    finally:
        db.close()


if __name__ == "__main__":
    run()
