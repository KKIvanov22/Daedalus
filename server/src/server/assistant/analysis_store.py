"""Owned, idempotent analysis jobs and transactional compute reservations.

No inference, authentication-signing or object-storage credentials are imported
by this module. The separate solver worker only needs database/queue access.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from server.domain.serialization import from_payload
from server.models import AnalysisArtifact, AnalysisDailyUsage, AnalysisEvent, AnalysisJob, AssistantMessage, AssistantScenario, AssistantSession, PcbBoard, PcbBoardRevision, Project
from .analysis_config import AnalysisSettings
from .dcp import DcpModel, Revision
from .engineering import ScenarioInput, scenario_digest
from .spice import NETLIST_VERSION, SpiceRunInput, generate_netlist
from .retention_policy import visible

ACTIVE = ("pending", "running")
WAKE_QUEUE = "pcb:analysis:wake"


def now():
    return datetime.now(timezone.utc)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def analysis_input_digest(revision_id, scenario, run, generated, *, target_snapshot_sha256=None, target_revision_id=None, phase=None):
    value={"revision_id": str(revision_id), "scenario_sha256": scenario_digest(scenario), "run": run.model_dump(mode="json"), "compiler": NETLIST_VERSION, "netlist_sha256": hashlib.sha256(generated.text.encode()).hexdigest()}
    if phase is not None:
        value["proposal_target"]={"phase":phase,"snapshot_sha256":target_snapshot_sha256,
            "revision_id":str(target_revision_id) if target_revision_id else None}
    return digest(value)


def artifact_usable():
    return ((AnalysisArtifact.pending_payload.is_not(None)) | (AnalysisArtifact.storage_status == "uploaded")) & ((AnalysisArtifact.last_error.is_(None)) | (AnalysisArtifact.last_error == "artifact_storage_unavailable"))


class CreateAnalysisRequest(DcpModel):
    client_request_id: uuid.UUID
    expected_rev: Revision
    scenario_id: uuid.UUID
    run: SpiceRunInput


def job_payload(job, revision):
    value={"job_id": str(job.job_id), "rev": revision, "scenario_id": str(job.scenario_id), "status": job.status,
            "cancel_requested": job.cancel_requested, "attempts": job.attempts, "cache_hit": job.cache_hit,
            "summary": job.summary, "error_code": job.error_code, "input_sha256": job.input_sha256,
            "artifact_available": job.artifact_id is not None, "event_sequence": job.event_sequence,
            "created_at": job.created_at.isoformat(), "compute_milliseconds": job.compute_milliseconds, "usage_uncertain_seconds": job.uncertain_seconds, "run": job.request["run"], "max_attempts": job.request["max_attempts"]}
    if job.proposal_pair_id is not None:
        value.update(proposal_pair_id=str(job.proposal_pair_id),proposal_phase=job.proposal_phase,
            target_revision_id=str(job.target_revision_id) if job.target_revision_id else None,
            target_snapshot_sha256=job.target_snapshot_sha256)
    return value


class AnalysisStore:
    def __init__(self, db, config=None):
        self.db = db
        self.config = config or AnalysisSettings.from_environment()

    def owned(self, job_id, user_id, *, lock=False):
        query = select(AnalysisJob).join(PcbBoardRevision, PcbBoardRevision.revision_id == AnalysisJob.board_revision_id).join(PcbBoard, PcbBoard.board_id == PcbBoardRevision.board_id).join(Project, Project.project_id == PcbBoard.project_id).where(AnalysisJob.job_id == job_id, AnalysisJob.owner_user_id == user_id, Project.owner_user_id == user_id)
        if lock:
            query = query.with_for_update(of=AnalysisJob).execution_options(populate_existing=True)
        job = self.db.scalar(query)
        if job is None:
            raise HTTPException(404, "Analysis job not found")
        if job.proposal_pair_id is not None:
            from server.models import AssistantEditProposal, AssistantEditTransaction, AssistantProposalSpicePair
            pair=self.db.get(AssistantProposalSpicePair,job.proposal_pair_id)
            if pair is None:raise HTTPException(404,"Analysis job not found")
            transaction=self.db.scalar(select(AssistantEditTransaction.transaction_id).where(AssistantEditTransaction.proposal_id==pair.proposal_id))
            if job.proposal_phase!="post_commit" and (pair.preview_result_sha256 is None or transaction is None):
                proposal=self.db.scalar(select(AssistantEditProposal).where(AssistantEditProposal.proposal_id==pair.proposal_id))
                if proposal is None or proposal.payload_json is None or proposal.expires_at<=now():
                    raise HTTPException(410,{"code":"proposal_spice_unavailable"})
                from .proposal_store import ProposalStore
                try:ProposalStore(self.db).artifact(proposal,now())
                except HTTPException:raise HTTPException(410,{"code":"proposal_spice_unavailable"}) from None
            if job.proposal_phase=="post_commit" and transaction is None:
                raise HTTPException(410,{"code":"proposal_spice_unavailable"})
        return job

    def publish(self, job, event_type, payload):
        job.event_sequence += 1
        self.db.add(AnalysisEvent(job_id=job.job_id, sequence=job.event_sequence, event_type=event_type, payload=payload))

    def create(self, board_id, user_id, body: CreateAnalysisRequest, *, message_id=None):
        request_hash = digest({"board_id": str(board_id), **body.model_dump(mode="json"), "message_id": str(message_id) if message_id else None})
        existing = self.db.scalar(select(AnalysisJob).where(AnalysisJob.owner_user_id == user_id, AnalysisJob.client_request_id == body.client_request_id))
        if existing:
            self.owned(existing.job_id, user_id)
            if existing.request_hash != request_hash:
                raise HTTPException(409, "Analysis request ID was already used for different input")
            return existing
        # Lock the parent before the board so archive backpressure is serialized
        # across different boards and project deletion cannot race submission.
        project = self.db.scalar(select(Project).join(PcbBoard, PcbBoard.project_id == Project.project_id).where(PcbBoard.board_id == board_id, Project.owner_user_id == user_id).with_for_update(of=Project))
        if project is None:
            raise HTTPException(404, "Board not found")
        board = self.db.scalar(select(PcbBoard).where(PcbBoard.board_id == board_id).with_for_update().execution_options(populate_existing=True))
        if board is None:
            raise HTTPException(404, "Board not found")
        # Recheck the idempotency key after the project lock; two concurrent
        # identical submissions must never reserve or enqueue twice.
        existing = self.db.scalar(select(AnalysisJob).where(AnalysisJob.owner_user_id == user_id, AnalysisJob.client_request_id == body.client_request_id))
        if existing:
            if existing.request_hash != request_hash:
                raise HTTPException(409, "Analysis request ID was already used for different input")
            return existing
        if board.current_revision != body.expected_rev:
            raise HTTPException(409, {"code": "stale_revision", "current_rev": board.current_revision})
        revision = self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board_id, PcbBoardRevision.revision == body.expected_rev))
        scenario = self.db.get(AssistantScenario, body.scenario_id)
        if revision is None or scenario is None or scenario.board_revision_id != revision.revision_id:
            raise HTTPException(404, "Scenario not found for this revision")
        if message_id:
            message = self.db.scalar(select(AssistantMessage).join(AssistantSession, AssistantSession.session_id == AssistantMessage.session_id).where(AssistantMessage.message_id == message_id, AssistantMessage.board_revision_id == revision.revision_id, AssistantSession.owner_user_id == user_id, AssistantSession.board_id == board_id, visible()))
            if message is None or message.status != "running" or message.cancel_requested:
                raise HTTPException(409, "Parent assistant turn is not running")
        inputs = ScenarioInput.model_validate(scenario.inputs)
        if inputs.spice is None:
            raise HTTPException(422, "Scenario has no explicit SPICE model bindings")
        try:
            generated = generate_netlist(from_payload(revision.canonical_payload), inputs.spice, body.run)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        day = now().date()
        reservation = (self.config.limits.wall_seconds+2)*self.config.max_attempts
        # Quota locks also serialize the user's submissions across projects.
        # Count active jobs only after these locks, never from a stale pre-lock
        # snapshot which could let concurrent requests exceed the active cap.
        self._reserve(user_id, project.project_id, day, reservation)
        counts = {}
        for field, value, cap in ((AnalysisJob.owner_user_id, user_id, self.config.user_active_jobs), (AnalysisJob.project_id, project.project_id, self.config.project_active_jobs)):
            count = self.db.scalar(select(func.count()).select_from(AnalysisJob).where(field == value, AnalysisJob.status.in_(ACTIVE)))
            if count >= cap:
                raise HTTPException(429, {"code": "analysis_concurrency_limit"}, headers={"Retry-After": "10"})
            counts[field.key] = count
        pending_bytes = self.db.scalar(select(func.coalesce(func.sum(AnalysisArtifact.size_bytes), 0)).where(AnalysisArtifact.project_id == project.project_id, AnalysisArtifact.pending_payload.is_not(None)))
        if pending_bytes+(counts["project_id"]+1)*self.config.artifact_max_bytes > self.config.project_pending_bytes:
            raise HTTPException(503, {"code": "analysis_archive_backpressure"}, headers={"Retry-After": "30"})
        job = AnalysisJob(job_id=uuid.uuid4(), board_revision_id=revision.revision_id, scenario_id=scenario.scenario_id, project_id=project.project_id, owner_user_id=user_id,
                          client_request_id=body.client_request_id, assistant_message_id=message_id, request_hash=request_hash,
                          input_sha256=analysis_input_digest(revision.revision_id, inputs, body.run, generated),
                          request={"run": body.run.model_dump(mode="json"), "max_attempts": self.config.max_attempts}, limits=self.config.limits.model_dump(), status="pending", cancel_requested=False,
                          attempts=0, cache_hit=False, summary={}, compute_milliseconds=0, uncertain_seconds=0, quota_day=day, reserved_seconds=reservation, event_sequence=0)
        try:
            self.db.add(job)
            self.db.flush()
            self.publish(job, "queued", {"rev": revision.revision})
            self.db.commit()
        except IntegrityError as error:
            self.db.rollback()
            if getattr(getattr(error.orig, "diag", None), "constraint_name", None) != "uq_analysis_job_request":
                raise
            # The database constraint covers reuse across different projects
            # (including submissions straddling the UTC quota-day boundary).
            existing = self.db.scalar(select(AnalysisJob).where(AnalysisJob.owner_user_id == user_id, AnalysisJob.client_request_id == body.client_request_id))
            if existing is None:
                raise
            self.owned(existing.job_id, user_id)
            if existing.request_hash != request_hash:
                raise HTTPException(409, "Analysis request ID was already used for different input") from error
            return existing
        return job

    def _usage(self, scope, scope_id, day):
        values = {"scope": scope, "scope_id": scope_id, "day": day}
        self.db.execute(insert(AnalysisDailyUsage).values(**values, used_seconds=0, reserved_seconds=0).on_conflict_do_nothing())
        return self.db.scalar(select(AnalysisDailyUsage).filter_by(**values).with_for_update())

    def _reserve(self, user_id, project_id, day, amount):
        for scope, scope_id, limit in (("project", project_id, self.config.project_daily_seconds), ("user", user_id, self.config.user_daily_seconds)):
            row = self._usage(scope, scope_id, day)
            if row.used_seconds+row.reserved_seconds+amount > limit:
                midnight = datetime.combine(day+timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
                raise HTTPException(429, {"code": "analysis_daily_budget"}, headers={"Retry-After": str(max(1, math.ceil((midnight-now()).total_seconds())))})
            row.reserved_seconds += amount

    def settle(self, job, *, uncertain=False):
        if not job.reserved_seconds:
            return
        charged = job.reserved_seconds if uncertain else min(job.reserved_seconds, math.ceil(job.compute_milliseconds/1000)+job.uncertain_seconds)
        for scope, scope_id in (("project", job.project_id), ("user", job.owner_user_id)):
            row = self._usage(scope, scope_id, job.quota_day)
            row.reserved_seconds -= job.reserved_seconds
            row.used_seconds += charged
        job.reserved_seconds = 0

    def cancel(self, job_id, user_id):
        job = self.owned(job_id, user_id, lock=True)
        jobs=[job]
        if job.proposal_pair_id is not None and job.proposal_phase in {"baseline","proposed"}:
            jobs=list(self.db.scalars(select(AnalysisJob).where(AnalysisJob.proposal_pair_id==job.proposal_pair_id,
                AnalysisJob.proposal_phase.in_(("baseline","proposed"))).order_by(AnalysisJob.job_id).with_for_update()))
        changed=False
        for item in jobs:
            if item.status in ACTIVE and not item.cancel_requested:
                item.cancel_requested = True
                self.publish(item, "cancel_requested", {"pair_id":str(item.proposal_pair_id)} if item.proposal_pair_id else {})
                changed=True
                if item.status == "pending":
                    item.status, item.finished_at, item.error_code = "cancelled", now(), "cancelled"
                    self.settle(item)
                    self.publish(item, "cancelled", {})
        if changed and job.proposal_pair_id is not None:
            from .proposal_spice import refresh_result
            refresh_result(self.db,job.proposal_pair_id)
        if changed:
            self.db.commit()
        return job
