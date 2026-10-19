"""Authenticated, revision-bound assistant gateway."""
from __future__ import annotations

from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import Field

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.context import BoardProjection
from server.assistant.dcp import DcpModel, Rect, Revision, packet
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.core.config import settings
from server.domain.serialization import from_payload
from server.services.pcb_service import PcbService
from server.services.rate_limit_service import RateLimitExceeded

router = APIRouter(prefix="/assistant", tags=["assistant"])


class ContextRequest(DcpModel):
    expected_rev: Revision
    text: Annotated[str, Field(max_length=16000)]
    selected: Annotated[list[str], Field(max_length=100)] = Field(default_factory=list)
    viewport_um: Rect | None = None
    level: Literal["L0", "L1"] = "L0"
    hops: Annotated[int, Field(strict=True, ge=0, le=8)] = 1
    max_nodes: Annotated[int, Field(strict=True, ge=1, le=1000)] = 100


def authorized_snapshot(board_id, current_user, db, limiter, expected_rev):
    service = PcbService(db)
    board = service.board_for_owner(board_id, current_user.user_id)
    revision = service.revision_for_board(board) if board else None
    if revision is None:
        raise HTTPException(404, "Board not found")
    try:
        limiter.check(namespace="assistant:read", subject=str(current_user.user_id), limit=settings.assistant_read_rate_limit, window_seconds=60)
    except RateLimitExceeded as error:
        raise HTTPException(429, "Assistant read limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error
    if revision.revision != expected_rev:
        raise HTTPException(409, {"code": "stale_revision", "current_rev": revision.revision})
    return BoardProjection(from_payload(revision.canonical_payload))


@router.post("/boards/{board_id}/context")
def get_context(board_id: uuid.UUID, body: ContextRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    projection = authorized_snapshot(board_id, current_user, db, limiter, body.expected_rev)
    try:
        context = projection.context(request_id=str(uuid.uuid4()), session_id="", text=body.text, selected=body.selected, viewport_um=body.viewport_um, level=body.level, hops=body.hops, max_nodes=body.max_nodes)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"context": packet(context), "overview": projection.overview()}


@router.post("/boards/{board_id}/tools")
def read_tool(board_id: uuid.UUID, body: ReadRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    projection = authorized_snapshot(board_id, current_user, db, limiter, body.expected_rev)
    return packet(ReadTools(projection, CursorCodec(settings.jwt_secret_key)).execute(body))
