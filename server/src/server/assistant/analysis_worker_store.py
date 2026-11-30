"""Transactional solver claims, attempt fencing, cache and durable completion."""
from datetime import timedelta
import uuid

from fastapi import HTTPException
from sqlalchemy import select

from server.models import (AnalysisArtifact, AnalysisJob, AssistantEditProposal, AssistantEditTransaction, AssistantMessage,
    AssistantProposalSpicePair, AssistantScenario, AssistantSession, PcbBoard, PcbBoardRevision, Project)
from server.domain.serialization import from_payload, to_payload
from server.domain.board_changes import content_hash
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
                AnalysisArtifact.target_revision_id==job.target_revision_id,
                AnalysisArtifact.proposal_phase==job.proposal_phase,
                AnalysisArtifact.target_snapshot_sha256==job.target_snapshot_sha256,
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
        if job.proposal_pair_id is not None:
            return self._proposal_inputs(job)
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

    def _proposal_inputs(self,job):
        pair=self.db.get(AssistantProposalSpicePair,job.proposal_pair_id)
        proposal=self.db.get(AssistantEditProposal,pair.proposal_id) if pair else None
        if pair is None or proposal is None or pair.owner_user_id!=job.owner_user_id or pair.base_revision_id!=job.board_revision_id or pair.scenario_id!=job.scenario_id:
            raise SolverError("proposal_input_changed")
        from .proposal_store import ProposalStore
        from .engineering import ScenarioInput,scenario_digest
        from .proposal_artifacts import validate_prepared
        from .analysis_store import analysis_input_digest
        store=ProposalStore(self.db)
        if job.proposal_phase in {"baseline","proposed"}:
            if proposal.payload_json is None or proposal.expires_at<=now() or proposal.payload_sha256!=pair.payload_sha256:
                raise SolverError("proposal_unavailable")
            try:artifact=__import__("json").loads(store.artifact(proposal,now()))
            except HTTPException as error:raise SolverError("proposal_unavailable") from error
            except (ValueError,TypeError,KeyError):raise SolverError("proposal_input_changed") from None
            revision=self.db.get(PcbBoardRevision,pair.base_revision_id)
            board_row=self.db.get(PcbBoard,pair.board_id)
            if revision is None or board_row is None or board_row.current_revision!=proposal.base_revision:
                raise SolverError("proposal_stale")
            if job.proposal_phase=="baseline":
                board=from_payload(revision.canonical_payload)
                expected_sha=pair.base_sha256
            else:
                try:
                    operations=validate_prepared(artifact["prepared_operations"])
                    replayed,_,_=store.service.preview(board_row,pair.base_revision_id,operations)
                    value=to_payload(replayed)
                    if value!=artifact["preview"]:raise ValueError()
                    board=from_payload(value)
                except (ValueError,KeyError,TypeError):raise SolverError("proposal_input_changed") from None
                expected_sha=pair.preview_sha256
            target_revision_id=revision.revision_id if job.proposal_phase=="baseline" else None
        elif job.proposal_phase=="post_commit":
            transaction=self.db.scalar(select(AssistantEditTransaction).where(AssistantEditTransaction.proposal_id==pair.proposal_id))
            if transaction is None or transaction.committed_revision_id!=job.target_revision_id or pair.preview_result_sha256 is None:
                raise SolverError("proposal_commit_unavailable")
            try:
                audit=__import__("json").loads(transaction.audit_json)
                approvals=audit.get("spice_acknowledgements",[])
                comparisons=audit.get("proposal_spice_comparisons",[])
                comparison=next((item for item in comparisons if item.get("pair_id")==str(pair.pair_id)),None)
                if pair.preview_result_sha256 not in approvals or comparison is None or content_hash(comparison)!=pair.preview_result_sha256:
                    raise ValueError()
            except (ValueError,KeyError,TypeError):raise SolverError("proposal_commit_provenance_changed") from None
            revision=self.db.get(PcbBoardRevision,transaction.committed_revision_id)
            if revision is None or content_hash(to_payload(from_payload(revision.canonical_payload)))!=transaction.committed_sha256:
                raise SolverError("proposal_commit_snapshot_changed")
            board=from_payload(revision.canonical_payload)
            expected_sha=transaction.committed_sha256
            target_revision_id=revision.revision_id
        else:
            raise SolverError("proposal_input_changed")
        if content_hash(to_payload(board))!=expected_sha or job.target_snapshot_sha256!=expected_sha or job.target_revision_id!=target_revision_id:
            raise SolverError("proposal_snapshot_changed")
        scenario_row=self.db.get(AssistantScenario,job.scenario_id)
        if scenario_row is None or scenario_row.board_revision_id!=pair.base_revision_id:
            raise SolverError("proposal_scenario_changed")
        scenario=ScenarioInput.model_validate(scenario_row.inputs)
        if scenario.spice is None or scenario_row.input_sha256!=scenario_digest(scenario) or scenario_digest(scenario)!=pair.scenario_sha256:
            raise SolverError("proposal_scenario_changed")
        request=SpiceRunInput.model_validate(job.request["run"])
        if request.model_dump(mode="json")!=pair.run:
            raise SolverError("proposal_run_changed")
        try:generated=generate_netlist(board,scenario.spice,request)
        except ValueError as error:raise SolverError("proposal_prerequisite_failed") from error
        digest=analysis_input_digest(pair.base_revision_id,scenario,request,generated,target_snapshot_sha256=expected_sha,
            target_revision_id=target_revision_id,phase=job.proposal_phase)
        if digest!=job.input_sha256:raise SolverError("proposal_input_changed")
        binding={"board_revision_id":str(pair.base_revision_id),"input_sha256":job.input_sha256,"scenario_id":str(pair.scenario_id),
            "target":{"phase":job.proposal_phase,"snapshot_sha256":expected_sha,
                "revision_id":str(target_revision_id) if target_revision_id else None}}
        return generated,request,self.effective_limits(job),binding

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
                                    target_revision_id=job.target_revision_id,proposal_phase=job.proposal_phase,
                                    target_snapshot_sha256=job.target_snapshot_sha256,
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
        if job.proposal_pair_id is not None:
            from .proposal_spice import refresh_result, refresh_post_result
            refresh_result(self.db,job.proposal_pair_id)
            refresh_post_result(self.db,job.proposal_pair_id)

    def fail(self, job_id, attempt, code, *, compute_ms=0, diagnostic=None):
        job = self._lock_job(job_id)
        if job is None or job.status != "running" or job.attempts != attempt:
            self.db.rollback()
            return
        diagnostic = SolverDiagnostic.model_validate(diagnostic) if diagnostic is not None else None
        job.compute_milliseconds += compute_ms
        cancelled = job.cancel_requested or self._parent_cancelled(job) or code in {"cancelled", "analysis_ownership_changed", "proposal_unavailable", "proposal_stale"}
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
