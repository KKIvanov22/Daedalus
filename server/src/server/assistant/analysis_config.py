"""Analysis-only settings; solver workers do not import inference/auth secrets."""
import os
from typing import Annotated
from pydantic import Field, model_validator
from .dcp import DcpModel
from .spice_runner import SolverLimits


class AnalysisSettings(DcpModel):
    limits: SolverLimits = Field(default_factory=SolverLimits)
    user_daily_seconds: Annotated[int, Field(strict=True, ge=1)] = 3600
    project_daily_seconds: Annotated[int, Field(strict=True, ge=1)] = 7200
    user_active_jobs: Annotated[int, Field(strict=True, ge=1, le=100)] = 2
    project_active_jobs: Annotated[int, Field(strict=True, ge=1, le=100)] = 4
    max_attempts: Annotated[int, Field(strict=True, ge=1, le=5)] = 2
    read_rate_limit: Annotated[int, Field(strict=True, ge=1)] = 120
    write_rate_limit: Annotated[int, Field(strict=True, ge=1)] = 20
    artifact_read_concurrency: Annotated[int, Field(strict=True, ge=1, le=32)] = 2
    artifact_max_bytes: Annotated[int, Field(strict=True, ge=1024, le=256*1024*1024)] = 64*1024*1024
    project_pending_bytes: Annotated[int, Field(strict=True, ge=1024)] = 256*1024*1024

    @model_validator(mode="after")
    def sufficient_reservations(self):
        if min(self.user_daily_seconds, self.project_daily_seconds) < (self.limits.wall_seconds+2)*self.max_attempts or self.project_pending_bytes < self.artifact_max_bytes:
            raise ValueError("Analysis quotas must accommodate one complete job reservation")
        return self

    @classmethod
    def from_environment(cls):
        prefix = "ASSISTANT_ANALYSIS_"
        limits = {key: int(os.environ[prefix+key.upper()]) for key in SolverLimits.model_fields if prefix+key.upper() in os.environ}
        values = {key: int(os.environ[prefix+key.upper()]) for key in cls.model_fields if key != "limits" and prefix+key.upper() in os.environ}
        return cls(limits=SolverLimits(**limits), **values)
