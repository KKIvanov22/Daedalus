"""JWT-protected, owner-scoped direct object-storage file endpoints."""

import uuid

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.api.routers.projects import owned_project_or_404
from server.core.config import settings
from server.models import ProjectFile
from server.schemas.project_file import (
    CreateUploadUrlRequest, PresignedDownloadResponse, PresignedUploadResponse, ProjectFileResponse,
)
from server.services.object_storage import ObjectStorageError, S3ObjectStorage
from server.services.project_file_service import FileNotReadyError, FileVerificationError, ProjectFileService
from server.services.rate_limit_service import RateLimitExceeded

router = APIRouter(prefix="/projects/{project_id}/files", tags=["project files"])


def file_or_404(project_id: uuid.UUID, file_id: uuid.UUID, db: DbSession) -> ProjectFile:
    file = db.scalar(select(ProjectFile).where(ProjectFile.project_id == project_id, ProjectFile.file_id == file_id))
    if file is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    return file


def apply_rate_limit(response: Response, limiter: RateLimiterDependency, subject: str, namespace: str, limit: int) -> None:
    try:
        result = limiter.check(namespace=namespace, subject=subject, limit=limit, window_seconds=3600)
    except RateLimitExceeded as error:
        raise HTTPException(status_code=429, detail="Rate limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error
    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(result.remaining)
    response.headers["RateLimit-Reset"] = str(result.retry_after_seconds)


@router.post("/upload-url", response_model=PresignedUploadResponse, status_code=status.HTTP_201_CREATED)
def create_upload_url(project_id: uuid.UUID, payload: CreateUploadUrlRequest, response: Response, current_user: CurrentUser, db: DbSession, rate_limiter: RateLimiterDependency) -> PresignedUploadResponse:
    project = owned_project_or_404(project_id, current_user, db)
    apply_rate_limit(response, rate_limiter, str(current_user.user_id), "project-files:upload-url", settings.project_file_upload_rate_limit)
    try:
        file, upload_url = ProjectFileService(db, S3ObjectStorage()).create_upload_url(project, payload)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ObjectStorageError as error:
        raise HTTPException(status_code=503, detail="Storage service is unavailable") from error
    return PresignedUploadResponse(file=ProjectFileResponse.model_validate(file), upload_url=upload_url, expires_in=settings.s3_presigned_url_seconds)


@router.post("/{file_id}/complete", response_model=ProjectFileResponse)
def complete_upload(project_id: uuid.UUID, file_id: uuid.UUID, response: Response, current_user: CurrentUser, db: DbSession, rate_limiter: RateLimiterDependency) -> ProjectFile:
    owned_project_or_404(project_id, current_user, db)
    apply_rate_limit(response, rate_limiter, str(current_user.user_id), "project-files:complete", settings.project_file_complete_rate_limit)
    try:
        return ProjectFileService(db, S3ObjectStorage()).complete(file_or_404(project_id, file_id, db))
    except FileVerificationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except FileNotReadyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ObjectStorageError as error:
        raise HTTPException(status_code=503, detail="Storage service is unavailable") from error


@router.get("", response_model=list[ProjectFileResponse])
def list_files(project_id: uuid.UUID, current_user: CurrentUser, db: DbSession) -> list[ProjectFile]:
    owned_project_or_404(project_id, current_user, db)
    return ProjectFileService(db).list_uploaded(project_id)


@router.post("/{file_id}/download-url", response_model=PresignedDownloadResponse)
def create_download_url(project_id: uuid.UUID, file_id: uuid.UUID, response: Response, current_user: CurrentUser, db: DbSession, rate_limiter: RateLimiterDependency) -> PresignedDownloadResponse:
    owned_project_or_404(project_id, current_user, db)
    apply_rate_limit(response, rate_limiter, str(current_user.user_id), "project-files:download-url", settings.project_file_download_rate_limit)
    try:
        url = ProjectFileService(db, S3ObjectStorage()).create_download_url(file_or_404(project_id, file_id, db))
    except FileNotReadyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ObjectStorageError as error:
        raise HTTPException(status_code=503, detail="Storage service is unavailable") from error
    return PresignedDownloadResponse(download_url=url, expires_in=settings.s3_presigned_url_seconds)


@router.delete("/{file_id}", status_code=status.HTTP_202_ACCEPTED)
def delete_file(project_id: uuid.UUID, file_id: uuid.UUID, response: Response, current_user: CurrentUser, db: DbSession, rate_limiter: RateLimiterDependency) -> None:
    owned_project_or_404(project_id, current_user, db)
    apply_rate_limit(response, rate_limiter, str(current_user.user_id), "project-files:delete", settings.project_file_delete_rate_limit)
    ProjectFileService(db, S3ObjectStorage()).schedule_delete(file_or_404(project_id, file_id, db))
