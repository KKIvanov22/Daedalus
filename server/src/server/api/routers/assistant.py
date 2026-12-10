"""Authenticated, revision-bound assistant gateway."""
from __future__ import annotations

from typing import Annotated, Literal
import uuid

import asyncio
import json
import time

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import Field, field_validator

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.context import BoardProjection
from server.assistant.dcp import DcpModel, Rect, Revision, packet
from server.assistant.projection_cache import RevisionProjectionCache
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.core.config import settings
from server.domain.serialization import from_payload
from server.services.pcb_service import PcbService
from server.services.rate_limit_service import RateLimitExceeded
from server.assistant.sessions import SessionStore, WAKE_QUEUE, message_payload
from server.database import SessionLocal
from server.services.redis_client import get_redis_client
from server.assistant.providers import PROVIDERS, ProviderError, provider_binding, resolve_config
from urllib.parse import urlparse
from server.models import AssistantMessage, AssistantSession, AssistantToolRun, AssistantScenario, AssistantScenarioRebinding, PcbBoard, PcbBoardRevision
from sqlalchemy import select, tuple_
from server.assistant.engineering import ScenarioInput
from server.assistant.scenarios import create_scenario, scenario_snapshot, scenario_metadata_query, scenario_metadata
from server.assistant.scenario_rebinding import HistoryCursor, preview as preview_rebinding, confirm as confirm_rebinding
from server.assistant.retention_policy import RetentionSettings, WAKE_QUEUE as RETENTION_WAKE_QUEUE, session_payload, visible
from server.assistant.conversation_retention import RetentionStore

router = APIRouter(prefix="/assistant", tags=["assistant"])
retention_policy = RetentionSettings.from_environment()
projection_cache = RevisionProjectionCache(settings.assistant_projection_cache_mib * 1024 * 1024)


class ContextRequest(DcpModel):
    expected_rev: Revision
    text: Annotated[str, Field(max_length=16000)]
    selected: Annotated[list[str], Field(max_length=100)] = Field(default_factory=list)
    viewport_um: Rect | None = None
    level: Literal["L0", "L1"] = "L0"
    hops: Annotated[int, Field(strict=True, ge=0, le=8)] = 1
    max_nodes: Annotated[int, Field(strict=True, ge=1, le=1000)] = 100


def read_limit(current_user, limiter):
    try:
        limiter.check(namespace="assistant:read", subject=str(current_user.user_id), limit=settings.assistant_read_rate_limit, window_seconds=60)
    except RateLimitExceeded as error:
        raise HTTPException(429, "Assistant read limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error


def authorized_snapshot(board_id, current_user, db, limiter, expected_rev):
    service = PcbService(db)
    board = service.board_for_owner(board_id, current_user.user_id)
    metadata = service.current_revision_metadata_for_board(board) if board else None
    if metadata is None:
        raise HTTPException(404, "Board not found")
    revision_id, revision_number = metadata
    read_limit(current_user, limiter)
    if revision_number != expected_rev:
        raise HTTPException(409, {"code": "stale_revision", "current_rev": revision_number})

    def build_projection():
        revision = service.revision_by_id_for_board(board, revision_id)
        if revision is None:
            raise HTTPException(404, "Board revision no longer exists")
        projection = BoardProjection(from_payload(revision.canonical_payload))
        canonical_bytes = len(json.dumps(revision.canonical_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        return projection, canonical_bytes * 8

    return projection_cache.get_or_build(board.board_id, revision_id, build_projection)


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
    revision_id = db.scalar(select(PcbBoardRevision.revision_id).where(PcbBoardRevision.board_id == board_id, PcbBoardRevision.revision == body.expected_rev))
    if revision_id is None:
        raise HTTPException(404, "Board revision no longer exists")
    return packet(ReadTools(projection, CursorCodec(settings.jwt_secret_key), scenario_snapshot(db, revision_id),
        owner_user_id=current_user.user_id,max_bytes=settings.assistant_max_tool_bytes).execute(body))


class CreateScenarioRequest(DcpModel):
    expected_rev: Revision
    inputs: ScenarioInput


@router.post("/boards/{board_id}/scenarios", status_code=201)
def save_scenario(board_id: uuid.UUID, body: CreateScenarioRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    authorized_snapshot(board_id, current_user, db, limiter, body.expected_rev)
    row = create_scenario(db, board_id, current_user.user_id, body.expected_rev, body.inputs)
    return {"scenario_id": str(row.scenario_id), "expected_rev": body.expected_rev, "input_sha256": row.input_sha256, "inputs": row.inputs, "input_provenance": "user_supplied_unverified"}


@router.get("/boards/{board_id}/scenarios/{scenario_id}")
def inspect_scenario(board_id: uuid.UUID, scenario_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, expected_rev: Annotated[int | None, Query(ge=1)] = None, rev: Annotated[int | None, Query(ge=1)] = None):
    board = PcbService(db).board_for_owner(board_id, current_user.user_id)
    if board is None:
        raise HTTPException(404, "Board not found")
    read_limit(current_user, limiter)
    if (expected_rev is None) == (rev is None):
        raise HTTPException(422, "Choose exactly one current expected_rev or explicit historical rev")
    if expected_rev is not None and board.current_revision != expected_rev:
        raise HTTPException(409, {"code": "stale_revision", "current_rev": board.current_revision})
    requested = rev if rev is not None else expected_rev
    row = db.scalar(select(AssistantScenario).join(PcbBoardRevision, PcbBoardRevision.revision_id == AssistantScenario.board_revision_id).where(AssistantScenario.scenario_id == scenario_id, PcbBoardRevision.board_id == board_id, PcbBoardRevision.revision == requested))
    if row is None:
        raise HTTPException(404, "Scenario not found for this revision")
    return {"scenario_id": str(row.scenario_id), "input_sha256": row.input_sha256, "inputs": row.inputs, "input_provenance": "user_supplied_unverified", "revision": requested, "board_current_revision": board.current_revision}


@router.get("/boards/{board_id}/scenarios")
def list_saved_scenarios(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, rev: Annotated[int | None, Query(ge=1)] = None, cursor: Annotated[str | None, Query(max_length=2048)] = None):
    board = PcbService(db).board_for_owner(board_id, current_user.user_id)
    if board is None:
        raise HTTPException(404, "Board not found")
    read_limit(current_user, limiter)
    codec = HistoryCursor(settings.jwt_secret_key)
    binding = {"board_id": str(board_id), "rev": rev, "tool": "saved_scenario_history"}
    try:
        boundary = codec.read(cursor, binding)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    query = scenario_metadata_query().add_columns(PcbBoardRevision.revision, AssistantScenario.created_at).join(PcbBoardRevision, PcbBoardRevision.revision_id == AssistantScenario.board_revision_id).where(PcbBoardRevision.board_id == board_id)
    if rev is not None:
        query = query.where(PcbBoardRevision.revision == rev)
    if boundary:
        query = query.where(tuple_(AssistantScenario.created_at, AssistantScenario.scenario_id) > boundary)
    rows = db.execute(query.order_by(AssistantScenario.created_at, AssistantScenario.scenario_id).limit(21)).all()
    complete = len(rows) <= 20
    return {"scenarios": [{**scenario_metadata(row[:-2]), "revision": row[-2]} for row in rows[:20]], "board_current_revision": board.current_revision,
            "complete": complete, "next_cursor": None if complete else codec.next(rows[19][-1], rows[19][0], binding)}


class RebindPreviewRequest(DcpModel):
    expected_rev: Revision
    cursor: Annotated[str | None, Field(max_length=2048)] = None


class RebindConfirmRequest(DcpModel):
    expected_rev: Revision
    review_token: Annotated[str, Field(min_length=1, max_length=4096)]
    acknowledge: Annotated[bool, Field(strict=True)]

    @field_validator("acknowledge")
    @classmethod
    def require_acknowledgement(cls, value):
        if not value:
            raise ValueError("Explicit acknowledgement is required")
        return value


@router.post("/boards/{board_id}/scenarios/{scenario_id}/rebind/preview")
def review_scenario_rebinding(board_id: uuid.UUID, scenario_id: uuid.UUID, body: RebindPreviewRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    read_limit(current_user, limiter)
    try:
        return preview_rebinding(db, board_id, current_user.user_id, body.expected_rev, scenario_id, settings.jwt_secret_key, body.cursor)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/boards/{board_id}/scenarios/{scenario_id}/rebind", status_code=201)
def save_scenario_rebinding(board_id: uuid.UUID, scenario_id: uuid.UUID, body: RebindConfirmRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    read_limit(current_user, limiter)
    row, record = confirm_rebinding(db, board_id, current_user.user_id, body.expected_rev, scenario_id, body.review_token, settings.jwt_secret_key)
    return {"scenario_id": str(row.scenario_id), "expected_rev": body.expected_rev, "inputs": row.inputs, "input_sha256": row.input_sha256,
            "input_provenance": "user_supplied_unverified", "rebinding_id": str(record.rebinding_id), "source_scenario_id": str(scenario_id), "review_sha256": record.review_sha256}


@router.get("/boards/{board_id}/scenarios/{scenario_id}/rebindings")
def scenario_rebinding_history(board_id: uuid.UUID, scenario_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, cursor: Annotated[str | None, Query(max_length=2048)] = None):
    board = PcbService(db).board_for_owner(board_id, current_user.user_id)
    if board is None:
        raise HTTPException(404, "Board not found")
    read_limit(current_user, limiter)
    target_rev = db.scalar(select(PcbBoardRevision.revision).select_from(AssistantScenario).join(PcbBoardRevision, PcbBoardRevision.revision_id == AssistantScenario.board_revision_id).where(AssistantScenario.scenario_id == scenario_id, PcbBoardRevision.board_id == board_id))
    if target_rev is None:
        raise HTTPException(404, "Scenario not found")
    binding = {"board_id": str(board_id), "scenario_id": str(scenario_id), "tool": "scenario_rebinding_history"}
    codec = HistoryCursor(settings.jwt_secret_key)
    try:
        boundary = codec.read(cursor, binding)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    query = select(AssistantScenarioRebinding, PcbBoardRevision.revision).join(AssistantScenario, AssistantScenario.scenario_id == AssistantScenarioRebinding.source_scenario_id).join(PcbBoardRevision, PcbBoardRevision.revision_id == AssistantScenario.board_revision_id).where(AssistantScenarioRebinding.target_scenario_id == scenario_id)
    if boundary:
        query = query.where(tuple_(AssistantScenarioRebinding.created_at, AssistantScenarioRebinding.rebinding_id) > boundary)
    rows = db.execute(query.order_by(AssistantScenarioRebinding.created_at, AssistantScenarioRebinding.rebinding_id).limit(21)).all()
    return {"records": [{"rebinding_id": str(row.rebinding_id), "source_scenario_id": str(row.source_scenario_id), "source_rev": source_rev,
                         "target_rev": target_rev, "input_sha256": row.input_sha256, "review_sha256": row.review_sha256, "review_version": row.review_version, "created_at": row.created_at.isoformat()} for row, source_rev in rows[:20]],
            "complete": len(rows) <= 20, "next_cursor": None if len(rows) <= 20 else codec.next(rows[19][0].created_at, rows[19][0].rebinding_id, binding)}


class CreateSessionRequest(DcpModel):
    board_id: uuid.UUID
    expected_rev: Revision
    provider_consent: bool = False
    provider_binding: Annotated[str, Field(min_length=64, max_length=64)] | None = None
    retention_days: Annotated[int, Field(strict=True, ge=1, le=3650)] | None = None


class MessageRequest(DcpModel):
    client_request_id: uuid.UUID
    expected_rev: Revision
    text: Annotated[str, Field(min_length=1, max_length=16000)]
    selected: Annotated[list[str], Field(max_length=100)] = Field(default_factory=list)
    viewport_um: Rect | None = None
    tier: Literal["fast", "standard", "deep"] = "standard"

    @field_validator("text")
    @classmethod
    def nonblank_text(cls, value):
        if not value.strip():
            raise ValueError("Message must not be blank")
        return value


def conversation_limit(limiter, user_id):
    try:
        limiter.check(namespace="assistant:conversation", subject=str(user_id), limit=settings.assistant_message_rate_limit, window_seconds=60)
    except RateLimitExceeded as error:
        raise HTTPException(429, "Assistant conversation limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error


@router.post("/sessions", status_code=201)
def create_session(body: CreateSessionRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    conversation_limit(limiter, current_user.user_id)
    session = SessionStore(db).create(body.board_id, current_user.user_id, body.expected_rev, body.provider_consent, body.provider_binding, body.retention_days)
    return session_payload(session, retention_policy)


@router.get("/boards/{board_id}/sessions")
def board_sessions(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limit: Annotated[int, Query(ge=1, le=100)] = 50):
    if PcbService(db).board_for_owner(board_id, current_user.user_id) is None:
        raise HTTPException(404, "Board not found")
    rows = db.scalars(select(AssistantSession).where(AssistantSession.board_id == board_id, AssistantSession.owner_user_id == current_user.user_id, visible()).order_by(AssistantSession.updated_at.desc()).limit(limit))
    return {"sessions": [session_payload(item, retention_policy) for item in rows]}


@router.get("/sessions/{session_id}")
def get_session(session_id: uuid.UUID, current_user: CurrentUser, db: DbSession, before: uuid.UUID | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 50):
    store = SessionStore(db)
    session = store.owned(session_id, current_user.user_id)
    return {**session_payload(session, retention_policy), "event_sequence": session.event_sequence, **store.messages(session_id, current_user.user_id, before, limit)}


class ConversationRetentionRequest(DcpModel):
    days: Annotated[int, Field(strict=True, ge=1, le=3650)]


class ConversationDeletionRequest(DcpModel):
    acknowledge: Annotated[bool, Field(strict=True)]

    @field_validator("acknowledge")
    @classmethod
    def require_acknowledgement(cls, value):
        if not value:
            raise ValueError("Explicit deletion acknowledgement is required")
        return value


@router.post("/sessions/{session_id}/retention")
def conversation_retention(session_id: uuid.UUID, body: ConversationRetentionRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    conversation_limit(limiter, current_user.user_id)
    return session_payload(RetentionStore(db, retention_policy).set_policy(session_id, current_user.user_id, body.days), retention_policy)


@router.get("/sessions/{session_id}/retention")
def get_conversation_retention(session_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    read_limit(current_user, limiter)
    return session_payload(SessionStore(db).owned(session_id, current_user.user_id), retention_policy)


@router.post("/sessions/{session_id}/delete", status_code=202)
def delete_conversation(session_id: uuid.UUID, body: ConversationDeletionRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    conversation_limit(limiter, current_user.user_id)
    result = RetentionStore(db, retention_policy).request_deletion(session_id, current_user.user_id)
    try:
        queue = get_redis_client()
        queue.lpush(RETENTION_WAKE_QUEUE, str(session_id))
        queue.ltrim(RETENTION_WAKE_QUEUE, 0, 999)
    except Exception:
        pass  # The durable tombstone is also discovered by the periodic sweep.
    return result


class ConsentRequest(DcpModel):
    provider_consent: bool
    provider_binding: Annotated[str, Field(min_length=64, max_length=64)] | None = None


@router.post("/sessions/{session_id}/consent")
def session_consent(session_id: uuid.UUID, body: ConsentRequest, current_user: CurrentUser, db: DbSession):
    session = SessionStore(db).consent(session_id, current_user.user_id, body.provider_consent, body.provider_binding)
    return session_payload(session, retention_policy)


@router.post("/sessions/{session_id}/messages", status_code=202)
def submit_message(session_id: uuid.UUID, body: MessageRequest, current_user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    conversation_limit(limiter, current_user.user_id)
    message = SessionStore(db).enqueue(session_id, current_user.user_id, body)
    if message.status == "pending":
        try:
            get_redis_client().lpush(WAKE_QUEUE, str(message.message_id))
            get_redis_client().ltrim(WAKE_QUEUE, 0, 999)
        except Exception:
            # The message is already durable. Workers scan PostgreSQL even if
            # the wake notification is lost; clients must not resubmit the turn.
            pass
    return message_payload(message)


@router.get("/capabilities")
def capabilities(current_user: CurrentUser):
    try:
        config = resolve_config()
        return {"ready": True, "provider": config.provider, "model": config.model, "provider_host": urlparse(config.base_url).hostname, "provider_binding": provider_binding(config), "providers": list(PROVIDERS), "requires_provider_consent": True, "retention_policy": retention_policy.public()}
    except ProviderError as error:
        return {"ready": False, "error_code": error.code, "providers": list(PROVIDERS), "requires_provider_consent": True, "retention_policy": retention_policy.public()}


@router.get("/sessions/{session_id}/messages/{message_id}/evidence")
def message_evidence(session_id: uuid.UUID, message_id: uuid.UUID, current_user: CurrentUser, db: DbSession, call_id: Annotated[str | None, Query(max_length=255)] = None):
    SessionStore(db).owned(session_id, current_user.user_id)
    message = db.scalar(select(AssistantMessage).where(AssistantMessage.message_id == message_id, AssistantMessage.session_id == session_id))
    if message is None:
        raise HTTPException(404, "Assistant message not found")
    query = select(AssistantToolRun).where(AssistantToolRun.message_id == message_id)
    if call_id:
        query = query.where(AssistantToolRun.call_id == call_id)
    runs = db.scalars(query.order_by(AssistantToolRun.created_at).limit(settings.assistant_max_tool_calls))
    return {"message_id": str(message_id), "runs": [{"call_id": item.call_id, "tool": item.tool, "result": item.result, "duration_ms": item.duration_ms} for item in runs]}


@router.post("/sessions/{session_id}/cancel")
def cancel_session(session_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    message = SessionStore(db).cancel(session_id, current_user.user_id)
    return {"message_id": str(message.message_id) if message else None, "status": message.status if message else "idle"}


@router.get("/sessions/{session_id}/events")
def session_events(session_id: uuid.UUID, request: Request, current_user: CurrentUser, db: DbSession, after: Annotated[int, Query(ge=0)] = 0):
    SessionStore(db).owned(session_id, current_user.user_id)
    last_id = request.headers.get("last-event-id")
    if last_id:
        try:
            after = max(after, int(last_id))
        except ValueError as error:
            raise HTTPException(422, "Invalid Last-Event-ID") from error
    user_id = current_user.user_id

    def read_events(cursor):
        with SessionLocal() as connection:
            events = SessionStore(connection).events(session_id, user_id, cursor)
            board_rev = connection.scalar(select(PcbBoard.current_revision).join(AssistantSession, AssistantSession.board_id == PcbBoard.board_id).where(AssistantSession.session_id == session_id))
            return events, board_rev

    async def stream():
        cursor = after
        deadline = time.monotonic() + 30
        observed_revision = None
        yield "retry: 1000\n\n"
        while time.monotonic() < deadline:
            if await request.is_disconnected():
                return
            try:
                events, board_rev = await asyncio.to_thread(read_events, cursor)
            except HTTPException:
                yield 'event: conversation_unavailable\ndata: {"sequence":0,"type":"conversation_unavailable","message_id":null,"payload":{}}\n\n'
                return
            if board_rev != observed_revision:
                observed_revision = board_rev
                revision_event = {"sequence": 0, "type": "board_revision", "message_id": None, "payload": {"rev": board_rev}}
                yield f"event: board_revision\ndata: {json.dumps(revision_event, separators=(',', ':'))}\n\n"
            for event in events:
                cursor = event["sequence"]
                yield f"id: {cursor}\nevent: {event['type']}\ndata: {json.dumps(event, separators=(',', ':'))}\n\n"
            if not events:
                yield ": heartbeat\n\n"
                await asyncio.sleep(0.5)
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
