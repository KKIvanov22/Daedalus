"""Run due project-file object storage cleanup work once."""

from server.database import SessionLocal
from server.services.object_storage import S3ObjectStorage
from server.services.storage_cleanup_service import StorageCleanupService


def run() -> None:
    db = SessionLocal()
    try:
        processed = StorageCleanupService(db).process_batch(S3ObjectStorage())
        print(f"Processed {processed} storage cleanup job(s)")
    finally:
        db.close()


if __name__ == "__main__":
    run()
