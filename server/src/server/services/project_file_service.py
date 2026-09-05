"""Project file lifecycle with database ownership and object-store verification."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from server.core.config import settings
from server.models import Project, ProjectFile
from server.schemas.project_file import CreateUploadUrlRequest
from server.services.object_storage import ObjectNotFoundError, ObjectStorage, ObjectStorageError
from server.services.storage_cleanup_service import StorageCleanupService


class FileNotReadyError(Exception):
    pass


class FileVerificationError(Exception):
    pass


class ProjectFileService:
    def __init__(self, db: Session, storage: ObjectStorage | None = None) -> None:
        self.db = db
        self.storage = storage

    def _storage(self) -> ObjectStorage:
        if self.storage is None:
            raise RuntimeError("Object storage is required for this operation")
        return self.storage

    def create_upload_url(self, project: Project, payload: CreateUploadUrlRequest) -> tuple[ProjectFile, str]:
        if payload.size_bytes > settings.project_file_max_bytes:
            raise ValueError("File exceeds the configured maximum size")
        if payload.content_type not in settings.project_file_allowed_content_types:
            raise ValueError("Content type is not allowed")
        file_id = uuid.uuid4()
        file = ProjectFile(
            file_id=file_id,
            project_id=project.project_id,
            object_key=f"projects/{project.project_id}/{file_id}",
            original_filename=payload.filename,
            content_type=payload.content_type,
            size_bytes=payload.size_bytes,
            status="pending",
        )
        self.db.add(file)
        self.db.commit()
        self.db.refresh(file)
        try:
            return file, self._storage().create_upload_url(key=file.object_key, content_type=file.content_type, size_bytes=file.size_bytes)
        except ObjectStorageError:
            self.db.delete(file)
            self.db.commit()
            raise

    def list_uploaded(self, project_id: uuid.UUID) -> list[ProjectFile]:
        return list(self.db.scalars(
            select(ProjectFile).where(ProjectFile.project_id == project_id, ProjectFile.status == "uploaded").order_by(ProjectFile.created_at.desc())
        ))

    def get_for_project(self, project_id: uuid.UUID, file_id: uuid.UUID) -> ProjectFile | None:
        return self.db.scalar(select(ProjectFile).where(ProjectFile.project_id == project_id, ProjectFile.file_id == file_id))

    def complete(self, file: ProjectFile) -> ProjectFile:
        if file.status != "pending":
            raise FileNotReadyError("File is not awaiting upload completion")
        try:
            metadata = self._storage().head(key=file.object_key)
        except ObjectNotFoundError as error:
            raise FileVerificationError("Uploaded object was not found") from error
        if metadata.size_bytes != file.size_bytes or metadata.content_type != file.content_type:
            file.status = "delete_pending"
            StorageCleanupService(self.db).enqueue_object(object_key=file.object_key, file_id=file.file_id)
            self.db.commit()
            raise FileVerificationError("Uploaded object metadata does not match the upload request")
        file.status = "uploaded"
        file.uploaded_at = datetime.now(timezone.utc)
        self.db.commit()
        self.db.refresh(file)
        return file

    def create_download_url(self, file: ProjectFile) -> str:
        if file.status != "uploaded":
            raise FileNotReadyError("File is not available for download")
        return self._storage().create_download_url(key=file.object_key)

    def schedule_delete(self, file: ProjectFile) -> None:
        if file.status in {"delete_pending", "delete_failed"}:
            return
        file.status = "delete_pending"
        StorageCleanupService(self.db).enqueue_object(object_key=file.object_key, file_id=file.file_id)
        self.db.commit()
