"""Admission limits for durable parsing, independent of inference budgets."""
import os
from typing import Annotated

from pydantic import Field, model_validator

from .dcp import DcpModel
from .document_parse_models import ParseLimits

WAKE_QUEUE = "pcb:document-parses:wake"


class ParseJobSettings(DcpModel):
    limits: ParseLimits = Field(default_factory=ParseLimits)
    read_seconds: Annotated[int, Field(strict=True, ge=1, le=120)] = 30
    user_active_jobs: Annotated[int, Field(strict=True, ge=1, le=20)] = 1
    project_active_jobs: Annotated[int, Field(strict=True, ge=1, le=20)] = 2
    user_daily_requests: Annotated[int, Field(strict=True, ge=1)] = 100
    project_daily_requests: Annotated[int, Field(strict=True, ge=1)] = 100
    user_storage_bytes: Annotated[int, Field(strict=True, ge=1024)] = 128*1024**2
    project_storage_bytes: Annotated[int, Field(strict=True, ge=1024)] = 64*1024**2
    read_rate_limit: Annotated[int, Field(strict=True, ge=1)] = 120
    write_rate_limit: Annotated[int, Field(strict=True, ge=1)] = 20

    @model_validator(mode="after")
    def fit_one_result(self):
        if min(self.user_storage_bytes, self.project_storage_bytes) < self.limits.output_bytes:
            raise ValueError("Parse storage must accommodate one maximum output")
        return self

    @classmethod
    def from_environment(cls):
        prefix = "ASSISTANT_PARSE_"
        values = {key: int(os.environ[prefix+key.upper()]) for key in cls.model_fields if key != "limits" and prefix+key.upper() in os.environ}
        limits = {key: int(os.environ[prefix+key.upper()]) for key in ParseLimits.model_fields if prefix+key.upper() in os.environ}
        return cls(limits=ParseLimits(**limits), **values)
