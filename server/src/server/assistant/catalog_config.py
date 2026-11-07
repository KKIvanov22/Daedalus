"""Independent catalog admission; active reviews reserve a future withdrawal."""
import os
from typing import Annotated

from pydantic import Field, model_validator

from .dcp import DcpModel

WITHDRAWAL_RESERVED_BYTES = 24576
MAX_RECORD_BYTES = 294912


class CatalogSettings(DcpModel):
    user_daily_reviews: Annotated[int, Field(strict=True, ge=1)] = 100
    project_daily_reviews: Annotated[int, Field(strict=True, ge=1)] = 200
    user_parts: Annotated[int, Field(strict=True, ge=1, le=100000)] = 10000
    project_parts: Annotated[int, Field(strict=True, ge=1, le=100000)] = 5000
    part_reviews: Annotated[int, Field(strict=True, ge=1, le=100000)] = 1000
    user_storage_bytes: Annotated[int, Field(strict=True, ge=1024)] = 256*1024**2
    project_storage_bytes: Annotated[int, Field(strict=True, ge=1024)] = 128*1024**2
    record_bytes: Annotated[int, Field(strict=True, ge=4096, le=MAX_RECORD_BYTES)] = MAX_RECORD_BYTES
    read_rate_limit: Annotated[int, Field(strict=True, ge=1)] = 120
    write_rate_limit: Annotated[int, Field(strict=True, ge=1)] = 20

    @model_validator(mode="after")
    def fit_one_review(self):
        if min(self.user_storage_bytes, self.project_storage_bytes) < self.record_bytes+WITHDRAWAL_RESERVED_BYTES:
            raise ValueError("Catalog storage must accommodate a review and withdrawal reservation")
        return self

    @classmethod
    def from_environment(cls):
        prefix = "ASSISTANT_CATALOG_"
        return cls(**{key: int(os.environ[prefix+key.upper()]) for key in cls.model_fields if prefix+key.upper() in os.environ})
