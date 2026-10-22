"""Transactional solver claims, attempt fencing, cache and durable completion."""
from datetime import timedelta
import uuid

from fastapi import HTTPException
from sqlalchemy import select

from server.models import AnalysisArtifact, AnalysisJob, AssistantMessage, AssistantSession, AssistantScenario, PcbBoard, PcbBoardRevision, Project
from server.domain.serialization import from_payload
from .analysis_config import AnalysisSettings
from .analysis_store import AnalysisStore, analysis_input_digest, artifact_usable, digest, now
from .engineering import ScenarioInput
from .spice import SpiceRunInput, generate_netlist
from .spice_runner import SolverError, SolverLimits
from .solver_diagnostics import SolverDiagnostic
from .retention_policy import unavailable


class AnalysisWorkerStore(AnalysisStore):
    def _lock_job(self, job_id, *, skip_locked=False):
        metadata = self.db.execute(select(AnalysisJob.project_id, PcbBoardRevision.board_id).join(PcbBoardRevision, PcbBoardRevision.revision_id == AnalysisJob.board_revision_id).where(AnalysisJob.job_id == job_id)).first()
        if metadata is None:
            return None
        if self.db.scalar(select(Project).where(Project.project_id == metadata.project_id).with_for_update(skip_locked=skip_locked)) is None:
            return None
        if self.db.scalar(select(PcbBoard).where(PcbBoard.board_id == metadata.board_id).with_for_update(skip_locked=skip_locked)) is None:
            return None
        return self.db.scalar(select(AnalysisJob).where(AnalysisJob.job_id == job_id).with_for_update(skip_locked=skip_locked).execution_options(populate_existing=True))

    def effective_limits(self, job):
        old = SolverLimits.model_validate(job.limits).model_dump()
        return SolverLimits(**{key: min(value, self.config.limits.model_dump()[key]) for key, value in old.items()})

    def claim(self, identity, *, job_id=None):
        query = select(AnalysisJob.job_id).where(AnalysisJob.status == "pending", AnalysisJob.available_at <= now())
        if job_id is not None:
            query = query.where(AnalysisJob.job_id == job_id)
        candidates = list(self.db.scalars(query.order_by(AnalysisJob.available_at, AnalysisJob.created_at).limit(20)))
        for candidate in candidates:
            job = self._lock_job(candidate, skip_locked=True)
            if job is None or job.status != "pending" or job.available_at > now():
                self.db.rollback()
                continue
            try:
                self.owned(job.job_id, job.owner_user_id)
            except HTTPException:
                self._terminal(job, "cancelled", "analysis_ownership_changed")
                self.db.commit()
                continue
            if job.cancel_requested or self._parent_cancelled(job):
                self._terminal(job, "cancelled", "cancelled")
                self.db.commit()
                continue
            if job.attempts >= min(job.request["max_attempts"], self.config.max_attempts):
                self._terminal(job, "failed", "analysis_retry_budget_exceeded")
                self.db.commit()
                continue
            limits = self.effective_limits(job)
            job.attempts += 1
            job.status, job.started_at, job.error_code = "running", now(), None
            job.lease_expires_at = now()+timedelta(seconds=limits.wall_seconds+60)
            job.cache_key = digest({"input": job.input_sha256, "solver": identity, "limits": limits.model_dump(), "artifact_schema": "analysis-artifact/1"})
            cached = self.db.scalar(select(AnalysisJob).join(AnalysisArtifact, AnalysisArtifact.artifact_id == AnalysisJob.artifact_id).where(
                AnalysisJob.job_id != job.job_id, AnalysisJob.board_revision_id == job.board_revision_id,
                AnalysisJob.status == "completed", AnalysisJob.cache_key == job.cache_key,
                AnalysisArtifact.size_bytes <= self.config.artifact_max_bytes, AnalysisArtifact.uncompressed_bytes <= self.config.artifact_max_bytes,
                artifact_usable()
            ).order_by(AnalysisJob.finished_at.desc()).limit(1))
            if cached:
                job.artifact_id, job.summary, job.cache_hit = cached.artifact_id, cached.summary, True
                self.publish(job, "cache_hit", {"artifact_id": str(cached.artifact_id)})
                self._terminal(job, "completed", None)
                self.db.commit()
                return {"cache_hit": True, "job_id": job.job_id}
            self.publish(job, "started", {"attempt": job.attempts})
            result = {"cache_hit": False, "job_id": job.job_id, "attempt": job.attempts}
            self.db.commit()
            return result
        return None

    def _parent_cancelled(self, job):
        if not job.assistant_message_id:
            return False
        parent = self.db.get(AssistantMessage, job.assistant_message_id)
        if parent is None or parent.cancel_requested or parent.status in {"cancelled", "failed", "stale"}:
            return True
        session = self.db.get(AssistantSession, parent.session_id)
        return session is None or unavailable(session)

    def control(self, job_id, attempt, *, heartbeat=False):
        job = self.db.scalar(select(AnalysisJob).where(AnalysisJob.job_id == job_id).with_for_update())
        if job is None or job.status != "running" or job.attempts != attempt:
            raise SolverError("analysis_attempt_superseded")
        if job.lease_expires_at is None or job.lease_expires_at <= now():
            raise SolverError("worker_lease_expired")
        try:
            self.owned(job_id, job.owner_user_id)
        except HTTPException as error:
            raise SolverError("analysis_ownership_changed") from error
        if job.cancel_requested or self._parent_cancelled(job):
            raise SolverError("cancelled")
        if heartbeat:
            job.lease_expires_at = now()+timedelta(seconds=self.effective_limits(job).wall_seconds+60)
            self.db.commit()

    def inputs(self, job_id, attempt):
        self.control(job_id, attempt)
        job = self.db.get(AnalysisJob, job_id)
        revision = self.db.get(PcbBoardRevision, job.board_revision_id)
        record = self.db.get(AssistantScenario, job.scenario_id)
        if revision is None or record is None or record.board_revision_id != revision.revision_id:
            raise SolverError("analysis_input_changed")
        scenario = ScenarioInput.model_validate(record.inputs)
        if scenario.spice is None:
            raise SolverError("analysis_input_changed")
        request = SpiceRunInput.model_validate(job.request["run"])
        generated = generate_netlist(from_payload(revision.canonical_payload), scenario.spice, request)
        if analysis_input_digest(revision.revision_id, scenario, request, generated) != job.input_sha256:
            raise SolverError("analysis_input_changed")
        binding = {"board_revision_id": str(revision.revision_id), "input_sha256": job.input_sha256, "scenario_id": str(job.scenario_id)}
        return generated, request, self.effective_limits(job), binding

    def complete(self, job_id, attempt, *, payload, uncompressed_bytes, sha256, summary, compute_ms):
        job = self._lock_job(job_id)
        if job is None or job.status != "running" or job.attempts != attempt:
            self.db.rollback()
            return False
        if job.lease_expires_at is None or job.lease_expires_at <= now():
            self.db.rollback()
            self.fail(job_id, attempt, "worker_lease_expired", compute_ms=compute_ms)
            return False
        if job.cancel_requested or self._parent_cancelled(job):
            job.compute_milliseconds += compute_ms
            self._terminal(job, "cancelled", "cancelled")
            self.db.commit()
            return False
        # Recheck permissions after computation. A transferred/deleted project
        # cannot receive a result through an old authorization snapshot.
        try:
            self.owned(job.job_id, job.owner_user_id)
        except HTTPException:
            job.compute_milliseconds += compute_ms
            self._terminal(job, "cancelled", "analysis_ownership_changed")
            self.db.commit()
            return False
        if max(len(payload), uncompressed_bytes) > self.config.artifact_max_bytes:
            raise SolverError("analysis_artifact_budget_exceeded")
        revision = self.db.get(PcbBoardRevision, job.board_revision_id)
        artifact_id = uuid.uuid4()
        artifact = AnalysisArtifact(artifact_id=artifact_id, project_id=job.project_id, board_revision_id=job.board_revision_id,
                                    object_key=f"projects/{job.project_id}/boards/{revision.board_id}/analyses/{artifact_id}/artifact.json.gz",
                                    sha256=sha256, size_bytes=len(payload), uncompressed_bytes=uncompressed_bytes, pending_payload=payload)
        self.db.add(artifact)
        self.db.flush()
        job.artifact_id, job.summary = artifact_id, summary
        job.compute_milliseconds += compute_ms
        self._terminal(job, "completed", None)
        self.db.commit()
        return True

    def _terminal(self, job, status, code):
        job.status, job.error_code, job.finished_at, job.lease_expires_at = status, code, now(), None
        self.settle(job)
        self.publish(job, status, {"error_code": code, "attempt": job.attempts, "usage_uncertain_seconds": job.uncertain_seconds})

    def fail(self, job_id, attempt, code, *, compute_ms=0, diagnostic=None):
        job = self._lock_job(job_id)
        if job is None or job.status != "running" or job.attempts != attempt:
            self.db.rollback()
            return
        diagnostic = SolverDiagnostic.model_validate(diagnostic) if diagnostic is not None else None
        job.compute_milliseconds += compute_ms
        cancelled = job.cancel_requested or self._parent_cancelled(job) or code in {"cancelled", "analysis_ownership_changed"}
        if diagnostic is not None and not cancelled:
            self.publish(job, "solver_diagnostics", {"attempt": attempt, "error_code": code, "input_sha256": job.input_sha256, "diagnostic": diagnostic.model_dump(mode="json")})
        retry = code in {"worker_stopped", "worker_lease_expired", "analysis_internal_error"} and job.attempts < min(job.request["max_attempts"], self.config.max_attempts)
        if retry and not cancelled:
            job.status, job.error_code, job.lease_expires_at = "pending", code, None
            job.available_at = now()+timedelta(seconds=min(60, 2**job.attempts))
            self.publish(job, "retry_scheduled", {"error_code": code, "attempt": job.attempts})
        else:
            self._terminal(job, "cancelled" if cancelled else "failed", "cancelled" if cancelled else code)
        self.db.commit()

    def recover_expired(self):
        candidate = self.db.scalar(select(AnalysisJob.job_id).where(AnalysisJob.status == "running", AnalysisJob.lease_expires_at < now()).order_by(AnalysisJob.lease_expires_at).limit(1))
        if candidate is None:
            return False
        job = self._lock_job(candidate, skip_locked=True)
        if job is None or job.status != "running" or job.lease_expires_at is None or job.lease_expires_at >= now():
            self.db.rollback()
            return False
        attempt = job.attempts
        # A vanished process has uncertain usage. Charge the whole bounded
        # attempt, retain the reservation for a possible pure-compute retry.
        job.uncertain_seconds += self.effective_limits(job).wall_seconds+2
        self.publish(job, "lease_expired", {"attempt": attempt, "usage_uncertain": True})
        self.db.flush()  # Preserve this event/counter before fail() refreshes locks.
        self.fail(job.job_id, attempt, "worker_lease_expired")
        return True
