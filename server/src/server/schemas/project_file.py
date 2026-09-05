"""Contracts for direct-to-object-storage project file transfers."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreateUploadUrlRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)

    @field_validator("filename")
    @classmethod
    def safe_filename(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value) or "/" in value or "\\" in value:
            raise ValueError("Filename must be a non-empty basename without control characters")
        return value

    @field_validator("content_type")
    @classmethod
    def normalized_content_type(cls, value: str) -> str:
        return value.split(";", 1)[0].strip().lower()


class ProjectFileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    file_id: uuid.UUID
    project_id: uuid.UUID
    original_filename: str
    content_type: str
    size_bytes: int
    status: str
    created_at: datetime
    uploaded_at: datetime | None


class PresignedUploadResponse(BaseModel):
    file: ProjectFileResponse
    upload_url: str
    expires_in: int


class PresignedDownloadResponse(BaseModel):
    download_url: str
    expires_in: int
