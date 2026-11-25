"""PostgreSQL-backed conversation state and serialized event publication."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import uuid

from fastapi import HTTPException
from sqlalchemy import exists, select

from server.models import AssistantEvent, AssistantMessage, AssistantSession, PcbBoard, User
from server.services.pcb_service import PcbService
from server.domain.serialization import from_payload

from .context import BoardProjection
from .quotas import reserve, settle
from .providers import ProviderError, provider_binding, resolve_config
from .retention_policy import RetentionSettings, now, touch, unavailable, visible


ACTIVE = ("pending", "running")
WAKE_QUEUE = "pcb:assistant:wake"


def configured_binding(tier="standard"):
    try:
        return provider_binding(resolve_config(tier))
    except ProviderError as error:
        raise HTTPException(503, {"code": error.code}) from error


def digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def cancel_owner_turns(db,user_id):
    """Caller holds the User lock and owns the complete logout transaction.

    Lock all selected sessions before settling any shared daily quota row.
    Enqueue takes the same actor lock, so an admitted pre-logout turn cannot
    appear behind this scan or create a draft after logout erases previews.
    """
    active=exists(select(AssistantMessage.message_id).where(AssistantMessage.session_id==AssistantSession.session_id,AssistantMessage.status.in_(ACTIVE)))
    sessions=list(db.scalars(select(AssistantSession).where(AssistantSession.owner_user_id==user_id,active).order_by(
        AssistantSession.session_id).with_for_update().execution_options(populate_existing=True)))
    store=SessionStore(db);count=0;instant=now()
    for session in sessions:
        message=db.scalar(select(AssistantMessage).where(AssistantMessage.session_id==session.session_id,AssistantMessage.status.in_(ACTIVE)).with_for_update().execution_options(populate_existing=True))
        if message is None:continue
        message.cancel_requested=True
        if message.status=="pending":
            message.status,message.finished_at="cancelled",instant
            settle(db,message,user_id)
        # publish() extends retention. Hidden/expired sessions must stay hidden.
        if not unavailable(session,instant):
            store.publish(session,"cancelled" if message.status=="cancelled" else "cancel_requested",{"message_id":str(message.message_id),"reason":"logout"},message.message_id)
        count+=1
    db.flush()
    return count


class SessionStore:
    def __init__(self, db):
        self.db = db

    def owned(self, session_id, user_id, *, lock=False):
        query = select(AssistantSession).join(PcbBoard, PcbBoard.board_id == AssistantSession.board_id).where(AssistantSession.session_id == session_id, AssistantSession.owner_user_id == user_id, PcbBoard.project.has(owner_user_id=user_id), visible())
        if lock:
            query = query.with_for_update(of=AssistantSession).execution_options(populate_existing=True)
        session = self.db.scalar(query)
        if session is None:
            raise HTTPException(404, "Assistant session not found")
        return session

    def publish(self, session, event_type, payload, message_id=None):
        """Caller holds the session lock until commit, including first creation."""
        if not unavailable(session):touch(session)
        session.event_sequence += 1
        event = AssistantEvent(session_id=session.session_id, sequence=session.event_sequence, message_id=message_id, event_type=event_type, payload=payload)
        self.db.add(event)
        return event

    def create(self, board_id, user_id, expected_rev, provider_consent, expected_provider=None, retention_days=None):
        service = PcbService(self.db)
        board = service.board_for_owner(board_id, user_id)
        revision = service.revision_for_board(board) if board else None
        if revision is None:
            raise HTTPException(404, "Board not found")
        if revision.revision != expected_rev:
            raise HTTPException(409, {"code": "stale_revision", "current_rev": revision.revision})
        binding = configured_binding() if provider_consent else None
        if expected_provider is not None and binding != expected_provider:
            raise HTTPException(409, {"code": "provider_changed"})
        from datetime import timedelta
        policy = RetentionSettings.from_environment()
        days = policy.default_days if retention_days is None else retention_days
        if type(days) is not int or not 1 <= days <= policy.max_days:
            raise HTTPException(422, {"code": "invalid_retention_days", "max_days": policy.max_days})
        session = AssistantSession(session_id=uuid.uuid4(), board_id=board_id, owner_user_id=user_id, provider_consent=provider_consent, provider_binding=binding, event_sequence=0, retention_days=days, expires_at=now()+timedelta(days=days))
        self.db.add(session)
        self.db.flush()
        self.publish(session, "session_created", {"board_id": str(board_id), "rev": expected_rev})
        self.db.commit()
        return session

    def enqueue(self, session_id, user_id, request):
        if self.db.scalar(select(User.user_id).where(User.user_id==user_id).with_for_update(key_share=True)) is None:
            raise HTTPException(404,"Assistant session not found")
        session = self.owned(session_id, user_id, lock=True)
        payload = request.model_dump(mode="json")
        request_hash = digest(payload)
        existing = self.db.scalar(select(AssistantMessage).where(AssistantMessage.session_id == session_id, AssistantMessage.client_request_id == request.client_request_id))
        if existing:
            if existing.request_hash != request_hash:
                raise HTTPException(409, "Client request ID was already used for different input")
            return existing
        if self.db.scalar(select(AssistantMessage.message_id).where(AssistantMessage.session_id == session_id, AssistantMessage.status.in_(ACTIVE)).limit(1)):
            raise HTTPException(409, {"code": "turn_in_progress"})
        if not session.provider_consent:
            raise HTTPException(403, {"code": "provider_consent_required"})
        if session.provider_binding != configured_binding(request.tier):
            raise HTTPException(403, {"code": "provider_consent_required"})
        board = PcbService(self.db).board_for_owner(session.board_id, user_id)
        revision = PcbService(self.db).revision_for_board(board) if board else None
        if revision is None:
            raise HTTPException(404, "Board not found")
        if revision.revision != request.expected_rev:
            raise HTTPException(409, {"code": "stale_revision", "current_rev": revision.revision})
        # Validate selection/viewport now; the worker rebuilds from this immutable revision.
        try:
            BoardProjection(from_payload(revision.canonical_payload)).context(request_id=str(request.client_request_id), session_id=str(session_id), text=request.text, selected=request.selected, viewport_um=request.viewport_um)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        message = AssistantMessage(message_id=uuid.uuid4(), session_id=session_id, client_request_id=request.client_request_id, board_revision_id=revision.revision_id, request_hash=request_hash, request=payload, status="pending", cancel_requested=False, usage={})
        reserve(self.db, message, user_id, board.project_id)
        self.db.add(message)
        self.db.flush()
        self.publish(session, "queued", {"message_id": str(message.message_id), "rev": revision.revision}, message.message_id)
        self.db.commit()
        return message

    def cancel(self, session_id, user_id):
        session = self.owned(session_id, user_id, lock=True)
        message = self.db.scalar(select(AssistantMessage).where(AssistantMessage.session_id == session_id, AssistantMessage.status.in_(ACTIVE)).with_for_update())
        if message is not None:
            message.cancel_requested = True
            if message.status == "pending":
                message.status = "cancelled"
                message.finished_at = datetime.now(timezone.utc)
                settle(self.db, message, user_id)
            self.publish(session, "cancelled" if message.status == "cancelled" else "cancel_requested", {"message_id": str(message.message_id)}, message.message_id)
            self.db.commit()
        return message

    def consent(self, session_id, user_id, consent, binding):
        session = self.owned(session_id, user_id, lock=True)
        expected = configured_binding() if consent else None
        if consent and binding != expected:
            raise HTTPException(409, {"code": "provider_changed"})
        session.provider_consent = consent
        session.provider_binding = expected
        self.publish(session, "consent_changed", {"provider_consent": consent})
        if not consent:
            message = self.db.scalar(select(AssistantMessage).where(AssistantMessage.session_id == session_id, AssistantMessage.status.in_(ACTIVE)).with_for_update())
            if message:
                message.cancel_requested = True
                if message.status == "pending":
                    message.status = "cancelled"
                    message.finished_at = datetime.now(timezone.utc)
                    settle(self.db, message, user_id)
                self.publish(session, "cancel_requested", {"message_id": str(message.message_id)}, message.message_id)
        self.db.commit()
        return session

    def events(self, session_id, user_id, after, limit=100):
        self.owned(session_id, user_id)
        rows = self.db.scalars(select(AssistantEvent).where(AssistantEvent.session_id == session_id, AssistantEvent.sequence > after).order_by(AssistantEvent.sequence).limit(limit))
        return [{"sequence": item.sequence, "type": item.event_type, "message_id": str(item.message_id) if item.message_id else None, "payload": item.payload} for item in rows]

    def messages(self, session_id, user_id, before=None, limit=50):
        self.owned(session_id, user_id)
        query = select(AssistantMessage).where(AssistantMessage.session_id == session_id)
        if before:
            marker = self.db.scalar(select(AssistantMessage).where(AssistantMessage.session_id == session_id, AssistantMessage.message_id == before))
            if marker is None:
                raise HTTPException(422, "Unknown message cursor")
            from sqlalchemy import tuple_
            query = query.where(tuple_(AssistantMessage.created_at, AssistantMessage.message_id) < (marker.created_at, marker.message_id))
        rows = list(self.db.scalars(query.order_by(AssistantMessage.created_at.desc(), AssistantMessage.message_id.desc()).limit(limit + 1)))
        return {"messages": [message_payload(item) for item in reversed(rows[:limit])], "next_cursor": str(rows[limit - 1].message_id) if len(rows) > limit else None}


def message_payload(message):
    return {"message_id": str(message.message_id), "session_id": str(message.session_id), "status": message.status, "request": message.request, "response": message.response, "error_code": message.error_code, "model": message.model, "usage": message.usage, "created_at": message.created_at.isoformat()}
