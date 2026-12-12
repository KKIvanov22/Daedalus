"""Durable turn worker. Redis wakes workers; PostgreSQL owns the job lifecycle."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import signal
import time
import traceback
import uuid
from fastapi import HTTPException

from sqlalchemy import exists, func, select

from server.assistant.context import BoardProjection
from server.assistant.dcp import packet
from server.assistant.orchestrator import Orchestrator, TurnBudget, TurnError
from server.assistant.providers import ProviderError, adapter_for, provider_binding, resolve_config
from server.assistant.reads import CursorCodec
from server.assistant.sessions import SessionStore, WAKE_QUEUE, digest
from server.assistant.quotas import settle
from server.assistant.retention_policy import visible, unavailable
from server.assistant.scenarios import scenario_snapshot
from server.assistant.analysis_tools import AnalysisTools
from server.assistant.catalog_tools import CatalogTools
from server.assistant.model_drafts import ModelDraftScope
from server.assistant.proposal_tools import ModelDraftTools
from server.assistant.turn_locks import lock_turn
from server.assistant.analysis_store import WAKE_QUEUE as ANALYSIS_WAKE_QUEUE
from server.core.config import settings
from server.database import SessionLocal
from server.domain.serialization import from_payload
from server.models import AssistantMessage, AssistantSession, AssistantToolRun, PcbBoard, PcbBoardRevision
from server.services.redis_client import get_redis_client

logger = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc)


def claim():
    with SessionLocal() as db:
        pending = exists(select(AssistantMessage.message_id).where(AssistantMessage.session_id == AssistantSession.session_id, AssistantMessage.status == "pending"))
        session = db.scalar(select(AssistantSession).where(pending, visible()).order_by(AssistantSession.updated_at).with_for_update(skip_locked=True).limit(1))
        if session is None:
            return None
        message = db.scalar(select(AssistantMessage).where(AssistantMessage.session_id == session.session_id, AssistantMessage.status == "pending").with_for_update().limit(1))
        message.status = "running"
        message.started_at = now()
        message.lease_expires_at = now() + timedelta(seconds=settings.assistant_turn_seconds + 30)
        SessionStore(db).publish(session, "started", {"message_id": str(message.message_id)}, message.message_id)
        message_id = message.message_id
        db.commit()
        return message_id


def recover_expired():
    with SessionLocal() as db:
        expired = exists(select(AssistantMessage.message_id).where(AssistantMessage.session_id == AssistantSession.session_id, AssistantMessage.status == "running", AssistantMessage.lease_expires_at < now()))
        session = db.scalar(select(AssistantSession).where(expired).with_for_update(skip_locked=True).limit(1))
        if session is None:
            return
        message = db.scalar(select(AssistantMessage).where(AssistantMessage.session_id == session.session_id, AssistantMessage.status == "running").with_for_update())
        message.status = "cancelled" if message.cancel_requested or unavailable(session) else "failed"
        message.error_code = "worker_lease_expired"
        message.finished_at = now()
        message.lease_expires_at = None
        settle(db, message, session.owner_user_id, uncertain=True)
        SessionStore(db).publish(session, message.status, {"message_id": str(message.message_id), "error_code": message.error_code}, message.message_id)
        db.commit()


def control(message_id, *, heartbeat=False):
    with SessionLocal() as db:
        message = db.scalar(select(AssistantMessage).where(AssistantMessage.message_id==message_id).with_for_update().execution_options(populate_existing=True)) if heartbeat else db.get(AssistantMessage, message_id)
        if message is None or message.status != "running":
            raise TurnError("turn_no_longer_running")
        session = db.get(AssistantSession, message.session_id)
        if session is None:
            raise TurnError("session_deleted")
        if unavailable(session):
            raise TurnError("cancelled")
        if not session.provider_consent:
            raise TurnError("provider_consent_required")
        try:
            SessionStore(db).owned(session.session_id, session.owner_user_id)
        except HTTPException as error:
            raise TurnError("session_deleted") from error
        if message.cancel_requested:
            raise TurnError("cancelled")
        if message.lease_expires_at is None or message.lease_expires_at<=db.scalar(select(func.clock_timestamp())):
            raise TurnError("worker_lease_expired")
        revision = db.get(PcbBoardRevision, message.board_revision_id)
        board = db.get(PcbBoard, session.board_id)
        if board is None or revision is None or revision.board_id != board.board_id or board.current_revision != revision.revision:
            raise TurnError("stale_revision")
        if heartbeat:
            message.lease_expires_at = now() + timedelta(seconds=settings.assistant_turn_seconds + 30)
            db.commit()


def update(message_id, event_type, payload, call=None, duration_ms=0):
    with SessionLocal() as db:
        message = db.get(AssistantMessage, message_id)
        if message is None:
            raise TurnError("session_deleted")
        session = db.scalar(select(AssistantSession).where(AssistantSession.session_id == message.session_id).with_for_update())
        if session is None:
            raise TurnError("session_deleted")
        db.refresh(message)
        if message.status != "running" or ((message.cancel_requested or unavailable(session)) and event_type != "usage"):
            raise TurnError("cancelled")
        if call:
            previous=db.scalar(select(AssistantToolRun).where(AssistantToolRun.message_id==message_id,AssistantToolRun.call_id==call.id))
            if previous is not None:
                if previous.tool!=call.name or previous.arguments_digest!=digest(call.arguments) or previous.result!=payload:
                    raise TurnError("tool_trace_conflict")
                return
            db.add(AssistantToolRun(message_id=message_id, call_id=call.id, tool=call.name, arguments_digest=digest(call.arguments), result=payload, duration_ms=duration_ms))
            event = {"call_id": call.id, "tool": call.name, "status": payload["status"]}
        else:
            event = payload
        if event_type == "usage":
            message.usage = payload
        elif event_type == "provider_started":
            message.usage = {**message.usage, "provider_inflight": True}
        SessionStore(db).publish(session, event_type, event, message_id)
        db.commit()


def finish(message_id, response=None, usage=None, error=None):
    with SessionLocal() as db:
        scope=lock_turn(db,message_id)
        if scope is None:return
        board,session,message=scope.board,scope.session,scope.message
        if message.status != "running":
            return
        revision = db.get(PcbBoardRevision, message.board_revision_id)
        if message.cancel_requested or unavailable(session):
            error = "cancelled"
        elif board is None or revision is None or revision.board_id != board.board_id or board.current_revision != revision.revision:
            error = "stale_revision"
        elif message.lease_expires_at is None or message.lease_expires_at<=db.scalar(select(func.clock_timestamp())):
            error="worker_lease_expired"
        if error:
            message.status = "cancelled" if error == "cancelled" else "stale" if error == "stale_revision" else "failed"
            message.error_code = error
            payload = {"message_id": str(message_id), "error_code": error}
        else:
            message.status = "completed"
            message.response = packet(response)
            payload = {"message_id": str(message_id), "response": message.response}
        if usage:
            message.usage = usage
        message.finished_at = now()
        message.lease_expires_at = None
        settle(db, message, session.owner_user_id, uncertain=bool(message.usage.get("provider_inflight")) or bool(message.usage.get("provider_billing_uncertain")) or error in {"worker_stopped", "turn_timeout", "worker_lease_expired", "provider_unavailable", "internal_error"})
        SessionStore(db).publish(session, message.status, payload, message_id)
        db.commit()


async def execute(message_id):
    try:
        with SessionLocal() as db:
            message = db.get(AssistantMessage, message_id)
            if message is None:
                raise TurnError("session_deleted")
            session = db.get(AssistantSession, message.session_id)
            if session is None or unavailable(session):
                raise TurnError("cancelled")
            SessionStore(db).owned(session.session_id, session.owner_user_id)
            if not session.provider_consent:
                raise TurnError("provider_consent_required")
            revision = db.get(PcbBoardRevision, message.board_revision_id)
            board = db.get(PcbBoard,session.board_id)
            if board is None or revision is None or revision.board_id != board.board_id or board.current_revision != revision.revision:
                raise TurnError("stale_revision")
            projection = BoardProjection(from_payload(revision.canonical_payload))
            scenarios = scenario_snapshot(db, revision.revision_id, session_factory=SessionLocal)
            request = message.request
            config = resolve_config(request.get("tier", "standard"))
            if session.provider_binding != provider_binding(config):
                raise TurnError("provider_consent_required")
            message.model = f"{config.provider}/{config.model}"
            history_rows = list(db.scalars(select(AssistantMessage).where(AssistantMessage.session_id == session.session_id, AssistantMessage.status == "completed").order_by(AssistantMessage.created_at.desc()).limit(settings.assistant_history_turns)))
            history = [{"user": item.request["text"], "assistant": item.response, "historical": True} for item in reversed(history_rows)]
            session_id = str(session.session_id)
            analysis_scope = dict(board_id=session.board_id, revision_id=revision.revision_id, revision=revision.revision, user_id=session.owner_user_id, message_id=message_id)
            draft_scope=ModelDraftScope(**analysis_scope,request_sha256=message.request_hash,model=message.model,provider_binding=session.provider_binding)
            db.commit()
        budget = TurnBudget(max_tool_calls=settings.assistant_max_tool_calls, max_analysis_jobs=settings.assistant_max_analysis_jobs, max_model_steps=settings.assistant_max_model_steps, max_output_tokens=settings.assistant_max_output_tokens, max_total_tokens=settings.assistant_max_total_tokens, max_context_bytes=settings.assistant_max_context_bytes, max_tool_bytes=settings.assistant_max_tool_bytes, wall_seconds=settings.assistant_turn_seconds)
        def wake_analysis(job_id):
            redis = get_redis_client()
            redis.lpush(ANALYSIS_WAKE_QUEUE, job_id)
            redis.ltrim(ANALYSIS_WAKE_QUEUE, 0, 999)

        analyses = AnalysisTools(session_factory=SessionLocal, wake=wake_analysis, **analysis_scope)
        catalog = CatalogTools(session_factory=SessionLocal,board_id=analysis_scope["board_id"],revision_id=analysis_scope["revision_id"],revision=analysis_scope["revision"],user_id=analysis_scope["user_id"],secret=settings.jwt_secret_key,max_bytes=budget.max_tool_bytes)
        drafts=ModelDraftTools(session_factory=SessionLocal,scope=draft_scope)
        orchestrator = Orchestrator(projection, adapter_for(config), CursorCodec(settings.jwt_secret_key), budget, scenarios, analyses, catalog,owner_user_id=analysis_scope["user_id"],drafts=drafts)

        async def check():
            await asyncio.to_thread(control, message_id)

        async def record(call, output, elapsed):
            await asyncio.to_thread(update, message_id, "tool_completed", output, call, elapsed)

        async def progress(event_type, payload):
            await asyncio.to_thread(update, message_id, event_type, payload)

        task = asyncio.create_task(orchestrator.run(request_id=str(message_id), session_id=session_id, text=request["text"], selected=request.get("selected", []), viewport_um=request.get("viewport_um"), history=history, check=check, record=record, progress=progress))
        try:
            next_heartbeat = 0
            while not task.done():
                await asyncio.wait([task], timeout=0.5)
                if not task.done():
                    heartbeat = time.monotonic() >= next_heartbeat
                    await asyncio.to_thread(control, message_id, heartbeat=heartbeat)
                    if heartbeat:
                        next_heartbeat = time.monotonic() + 5
            response, usage = await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await asyncio.to_thread(finish, message_id, response, usage)
    except (TurnError, ProviderError) as error:
        await asyncio.to_thread(finish, message_id, error=error.code)
    except HTTPException:
        await asyncio.to_thread(finish, message_id, error="session_deleted")
    except asyncio.CancelledError:
        await asyncio.to_thread(finish, message_id, error="worker_stopped")
        raise
    except Exception as error:
        # Never log proprietary board content, prompts, provider bodies or credentials.
        frames = [(frame.filename.rsplit("/", 1)[-1], frame.lineno, frame.name) for frame in traceback.extract_tb(error.__traceback__)]
        logger.error("Assistant turn failed: message_id=%s exception_type=%s frames=%s", message_id, type(error).__name__, frames)
        await asyncio.to_thread(finish, message_id, error="internal_error")


async def serve():
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stopped.set)
        except NotImplementedError:
            pass
    while not stopped.is_set():
        await asyncio.to_thread(recover_expired)
        message_id = await asyncio.to_thread(claim)
        if message_id:
            task = asyncio.create_task(execute(message_id))
            stop_task = asyncio.create_task(stopped.wait())
            await asyncio.wait([task, stop_task], return_when=asyncio.FIRST_COMPLETED)
            if stopped.is_set() and not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            stop_task.cancel()
            await asyncio.gather(stop_task, return_exceptions=True)
        else:
            try:
                await asyncio.to_thread(get_redis_client().brpop, WAKE_QUEUE, 1)
            except Exception:
                logger.warning("Assistant wake queue unavailable; durable pending jobs remain in PostgreSQL")
                await asyncio.sleep(1)


def run():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve())


if __name__ == "__main__":
    run()
