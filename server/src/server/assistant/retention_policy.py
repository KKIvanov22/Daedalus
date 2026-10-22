"""Conversation privacy policy, independent of inference configuration."""
from datetime import datetime, timedelta, timezone
import os
from typing import Annotated

from pydantic import Field, model_validator
from sqlalchemy import and_, func, or_

from .dcp import DcpModel
from server.models import AssistantSession

WAKE_QUEUE = "pcb:assistant:retention:wake"


class RetentionSettings(DcpModel):
    default_days: Annotated[int, Field(strict=True, ge=1, le=3650)] = 30
    max_days: Annotated[int, Field(strict=True, ge=1, le=3650)] = 365
    cleanup_batch: Annotated[int, Field(strict=True, ge=1, le=500)] = 50
    message_batch: Annotated[int, Field(strict=True, ge=1, le=500)] = 100
    interval_seconds: Annotated[int, Field(strict=True, ge=1, le=3600)] = 30

    @model_validator(mode="after")
    def valid_default(self):
        if self.default_days > self.max_days:
            raise ValueError("Retention default must not exceed the configured maximum")
        return self

    @classmethod
    def from_environment(cls):
        return cls(**{key: int(os.environ["ASSISTANT_RETENTION_"+key.upper()]) for key in cls.model_fields if "ASSISTANT_RETENTION_"+key.upper() in os.environ})

    def public(self):
        return {"default_days": self.default_days, "max_days": self.max_days}


def now():
    return datetime.now(timezone.utc)


def visible():
    return and_(AssistantSession.deleted_at.is_(None), or_(AssistantSession.expires_at.is_(None), AssistantSession.expires_at > func.now()))


def unavailable(session, instant=None):
    instant = instant or now()
    return session.deleted_at is not None or (session.expires_at is not None and session.expires_at <= instant)


def touch(session, instant=None):
    instant = instant or now()
    # Reads and background polling never extend privacy deadlines; actual
    # conversation activity does. Expired/deleted sessions cannot be revived.
    if not unavailable(session, instant):
        session.updated_at = instant
        if session.retention_days is not None:
            session.expires_at = instant + timedelta(days=session.retention_days)


def session_payload(session, policy=None):
    return {"session_id": str(session.session_id), "board_id": str(session.board_id), "provider_consent": session.provider_consent,
            "provider_binding": session.provider_binding, "created_at": session.created_at.isoformat(), "retention_days": session.retention_days,
            "expires_at": session.expires_at.isoformat() if session.expires_at is not None else None,
            "retention_policy": (policy or RetentionSettings.from_environment()).public()}
