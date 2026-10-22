"""Owner privacy controls and bounded, nonblocking conversation erasure.

Read access ends at deletion request/expiry. Physical erasure waits for bounded
work and quota settlement; completed engineering analyses remain independent.
"""
from datetime import timedelta
import logging

from fastapi import HTTPException
from sqlalchemy import delete, exists, func, or_, select, union_all

from server.models import AnalysisJob, AssistantMessage, AssistantSession, PcbBoard, Project
from .analysis_store import AnalysisStore, ACTIVE as ANALYSIS_ACTIVE
from .quotas import settle
from .retention_policy import RetentionSettings, now, touch, unavailable, visible
from .spice_runner import SolverLimits

logger = logging.getLogger(__name__)
ACTIVE = ("pending", "running")


def needs_cleanup():
    return or_(AssistantSession.deleted_at.is_not(None), AssistantSession.expires_at <= func.now())


class RetentionStore:
    def __init__(self, db, policy=None):
        self.db = db
        self.policy = policy or RetentionSettings.from_environment()

    def _owned(self, session_id, user_id, *, include_deleted=False):
        query = select(AssistantSession).join(PcbBoard, PcbBoard.board_id == AssistantSession.board_id).join(Project, Project.project_id == PcbBoard.project_id).where(AssistantSession.session_id == session_id, AssistantSession.owner_user_id == user_id, Project.owner_user_id == user_id)
        if not include_deleted:
            query = query.where(visible())
        session = self.db.scalar(query.with_for_update(of=AssistantSession).execution_options(populate_existing=True))
        if session is None:
            raise HTTPException(404, "Assistant session not found")
        return session

    def set_policy(self, session_id, user_id, days):
        if type(days) is not int or not 1 <= days <= self.policy.max_days:
            raise HTTPException(422, {"code": "invalid_retention_days", "max_days": self.policy.max_days})
        session = self._owned(session_id, user_id)
        session.retention_days = days
        touch(session)
        # Import locally: SessionStore depends only on the policy helpers.
        from .sessions import SessionStore
        SessionStore(self.db).publish(session, "retention_changed", {"retention_days": days})
        self.db.commit()
        return session

    def request_deletion(self, session_id, user_id):
        session = self._owned(session_id, user_id, include_deleted=True)
        if session.deleted_at is None:
            session.deleted_at = now()
            session.cleanup_after = session.deleted_at
            session.provider_consent, session.provider_binding = False, None
            # Stop inference immediately; cleanup handles independent solver
            # reservations under project/board/job locks, outside this lock.
            message = self.db.scalar(select(AssistantMessage).where(AssistantMessage.session_id == session_id, AssistantMessage.status.in_(ACTIVE)).with_for_update())
            if message is not None:
                message.cancel_requested = True
                if message.status == "pending":
                    message.status, message.finished_at = "cancelled", now()
                    settle(self.db, message, user_id)
            self.db.commit()
        return {"session_id": str(session_id), "status": "deletion_requested", "deletion_requested_at": session.deleted_at.isoformat()}

    def _lock(self, session_id):
        meta = self.db.execute(select(AssistantSession.board_id, PcbBoard.project_id).join(PcbBoard, PcbBoard.board_id == AssistantSession.board_id).where(AssistantSession.session_id == session_id)).first()
        if meta is None:
            return None
        # Never wait on a parent while holding a session. This also lets the
        # existing inference worker finish/cancel while cleanup is competing.
        if self.db.scalar(select(Project.project_id).where(Project.project_id == meta.project_id).with_for_update(skip_locked=True)) is None:
            return None
        if self.db.scalar(select(PcbBoard.board_id).where(PcbBoard.board_id == meta.board_id).with_for_update(skip_locked=True)) is None:
            return None
        return self.db.scalar(select(AssistantSession).where(AssistantSession.session_id == session_id).with_for_update(skip_locked=True).execution_options(populate_existing=True))

    def process(self, session_id):
        session = self._lock(session_id)
        instant = now()
        if session is None or not unavailable(session, instant) or (session.cleanup_after is not None and session.cleanup_after > instant):
            self.db.rollback()
            return {"skipped": 1}
        session.deleted_at = session.deleted_at or instant
        session.provider_consent, session.provider_binding = False, None
        session.cleanup_error = None
        # Reserved terminal records are included so erasure cannot strand quota.
        messages = list(self.db.scalars(select(AssistantMessage).where(AssistantMessage.session_id == session_id,
                         or_(AssistantMessage.status.in_(ACTIVE), AssistantMessage.reserved_tokens > 0))
                         .order_by(AssistantMessage.created_at, AssistantMessage.message_id).limit(self.policy.message_batch)
                         .with_for_update(skip_locked=True).execution_options(populate_existing=True)))
        for message in messages:
            if message.status in ACTIVE:
                message.cancel_requested = True
                expired_lease = message.lease_expires_at is None or message.lease_expires_at <= instant
                if message.status == "pending" or expired_lease:
                    uncertain = message.status == "running"
                    message.status, message.error_code = "cancelled", "cancelled"
                    message.finished_at, message.lease_expires_at = instant, None
                    settle(self.db, message, session.owner_user_id, uncertain=uncertain)
            elif message.reserved_tokens:
                settle(self.db, message, session.owner_user_id, uncertain=bool(message.usage.get("provider_inflight")))
        parents = select(AssistantMessage.message_id).where(AssistantMessage.session_id == session_id)
        jobs = list(self.db.scalars(select(AnalysisJob).where(AnalysisJob.assistant_message_id.in_(parents),
                         or_(AnalysisJob.status.in_(ANALYSIS_ACTIVE), AnalysisJob.reserved_seconds > 0))
                         .order_by(AnalysisJob.created_at, AnalysisJob.job_id).limit(self.policy.message_batch)
                         .with_for_update(skip_locked=True).execution_options(populate_existing=True)))
        analysis_store = AnalysisStore(self.db)
        for job in jobs:
            if job.status in ANALYSIS_ACTIVE:
                if not job.cancel_requested:
                    job.cancel_requested = True
                    analysis_store.publish(job, "cancel_requested", {"reason": "conversation_deleted"})
                expired_lease = job.lease_expires_at is None or job.lease_expires_at <= instant
                if job.status == "pending" or expired_lease:
                    if job.status == "running":
                        job.uncertain_seconds += SolverLimits.model_validate(job.limits).wall_seconds + 2
                    job.status, job.error_code, job.finished_at, job.lease_expires_at = "cancelled", "cancelled", instant, None
                    analysis_store.settle(job)
                    analysis_store.publish(job, "cancelled", {"attempt": job.attempts, "reason": "conversation_deleted", "usage_uncertain_seconds": job.uncertain_seconds})
            elif job.reserved_seconds:
                analysis_store.settle(job)
        self.db.flush()
        active_job = exists(select(AnalysisJob.job_id).where(AnalysisJob.assistant_message_id == AssistantMessage.message_id,
                            or_(AnalysisJob.status.in_(ANALYSIS_ACTIVE), AnalysisJob.reserved_seconds > 0)))
        selected = list(self.db.scalars(select(AssistantMessage.message_id).where(AssistantMessage.session_id == session_id,
                         AssistantMessage.status.not_in(ACTIVE), AssistantMessage.reserved_tokens == 0, ~active_job)
                         .order_by(AssistantMessage.created_at, AssistantMessage.message_id).limit(self.policy.message_batch)
                         .with_for_update(skip_locked=True)))
        if selected:
            # FK SET NULL updates also need job locks. Skip a busy terminal job
            # rather than deadlocking a concurrent owned cancellation/read.
            links = list(self.db.execute(select(AnalysisJob.job_id, AnalysisJob.assistant_message_id).where(AnalysisJob.assistant_message_id.in_(selected))))
            locked = set(self.db.scalars(select(AnalysisJob.job_id).where(AnalysisJob.assistant_message_id.in_(selected)).with_for_update(skip_locked=True)))
            blocked = {parent for job_id, parent in links if job_id not in locked}
            selected = [key for key in selected if key not in blocked]
            if selected:
                self.db.execute(delete(AssistantMessage).where(AssistantMessage.message_id.in_(selected)), execution_options={"synchronize_session": False})
        remains = self.db.scalar(select(AssistantMessage.message_id).where(AssistantMessage.session_id == session_id).limit(1)) is not None
        if not remains:
            self.db.execute(delete(AssistantSession).where(AssistantSession.session_id == session_id), execution_options={"synchronize_session": False})
        else:
            session.cleanup_after = instant + timedelta(seconds=1 if selected else 5)
        self.db.commit()
        return {"purged": int(not remains), "pending": int(remains), "messages_deleted": len(selected)}

    def process_batch(self):
        due = or_(AssistantSession.cleanup_after.is_(None), AssistantSession.cleanup_after <= func.now())
        # Each branch uses its deadline index before a bounded merge. A large
        # expired backlog must not require sorting the entire conversation table.
        cap = self.policy.cleanup_batch * 4
        deleted = select(AssistantSession.session_id, AssistantSession.deleted_at.label("deadline")).where(AssistantSession.deleted_at.is_not(None), due).order_by(AssistantSession.deleted_at, AssistantSession.session_id).limit(cap)
        expired = select(AssistantSession.session_id, AssistantSession.expires_at.label("deadline")).where(AssistantSession.deleted_at.is_(None), AssistantSession.expires_at <= func.now(), due).order_by(AssistantSession.expires_at, AssistantSession.session_id).limit(cap)
        queued = union_all(deleted, expired).subquery()
        candidates = list(self.db.scalars(select(queued.c.session_id).order_by(queued.c.deadline, queued.c.session_id).limit(cap)))
        counts = {"purged": 0, "pending": 0, "messages_deleted": 0, "skipped": 0, "failed": 0}
        processed = 0
        for session_id in candidates:
            if processed >= self.policy.cleanup_batch:
                break
            try:
                result = self.process(session_id)
            except Exception as error:
                self.db.rollback()
                logger.error("Conversation cleanup failed exception=%s", type(error).__name__)
                # Defer a bad record so it cannot permanently starve later data.
                row = self.db.scalar(select(AssistantSession).where(AssistantSession.session_id == session_id).with_for_update(skip_locked=True))
                if row is not None:
                    row.cleanup_after, row.cleanup_error = now()+timedelta(seconds=60), "retention_cleanup_failed"
                    self.db.commit()
                result = {"failed": 1}
            for key, value in result.items():
                counts[key] += value
            processed += int(not result.get("skipped"))
        return counts
