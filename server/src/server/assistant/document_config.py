"""Document policy/configuration; workers need no inference or signing secrets."""
import json
import os
from typing import Annotated

from pydantic import Field, model_validator

from .dcp import DcpModel
from .document_sources import DocumentLimits, DocumentSource

WAKE_QUEUE = "pcb:documents:wake"


class DocumentSettings(DcpModel):
    limits: DocumentLimits = Field(default_factory=DocumentLimits)
    user_active_jobs: Annotated[int, Field(strict=True, ge=1, le=20)] = 2
    project_active_jobs: Annotated[int, Field(strict=True, ge=1, le=20)] = 4
    user_daily_requests: Annotated[int, Field(strict=True, ge=1)] = 100
    project_daily_requests: Annotated[int, Field(strict=True, ge=1)] = 100
    user_storage_bytes: Annotated[int, Field(strict=True, ge=1024)] = 512*1024**2
    project_storage_bytes: Annotated[int, Field(strict=True, ge=1024)] = 256*1024**2
    read_rate_limit: Annotated[int, Field(strict=True, ge=1)] = 120
    write_rate_limit: Annotated[int, Field(strict=True, ge=1)] = 20
    download_concurrency: Annotated[int, Field(strict=True, ge=1, le=16)] = 2

    @model_validator(mode="after")
    def fit_one_document(self):
        if min(self.user_storage_bytes, self.project_storage_bytes) < self.limits.document_bytes:
            raise ValueError("Storage budgets must accommodate one maximum-size document")
        return self

    @classmethod
    def from_environment(cls):
        prefix = "ASSISTANT_DOCUMENT_"
        values = {key: int(os.environ[prefix+key.upper()]) for key in cls.model_fields if key != "limits" and prefix+key.upper() in os.environ}
        limits = {key: int(os.environ[prefix+key.upper()]) for key in DocumentLimits.model_fields if prefix+key.upper() in os.environ}
        return cls(limits=DocumentLimits(**limits), **values)


def configured_sources():
    raw = os.environ.get("ASSISTANT_DOCUMENT_SOURCES_JSON", "[]")
    if len(raw.encode()) > 65536:
        raise ValueError("Document source registry exceeds its byte budget")
    values = json.loads(raw)
    if not isinstance(values, list) or len(values) > 32:
        raise ValueError("Configure at most 32 document sources")
    sources = [DocumentSource.model_validate(value) for value in values]
    if len({source.source_id for source in sources}) != len(sources):
        raise ValueError("Duplicate document source ID")
    return {source.source_id: source for source in sources}
