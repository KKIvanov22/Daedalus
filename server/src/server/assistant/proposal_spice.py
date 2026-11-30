"""Owned, durable paired solver runs for immutable edit previews."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import uuid
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import undefer

from server.domain.board_changes import canonical_json, content_hash
from server.domain.serialization import from_payload, to_payload
from server.models import (AnalysisArtifact, AnalysisJob, AssistantEditProposal, AssistantEditTransaction,
    AssistantProposalSpicePair, AssistantScenario, PcbBoard, PcbBoardRevision, Project)
from .analysis_config import AnalysisSettings
from .analysis_store import ACTIVE, AnalysisStore, analysis_input_digest, artifact_usable, digest, now
from .engineering import ScenarioInput, scenario_digest
from .dcp import DcpModel
from .proposal_artifacts import validate_prepared
from .proposal_store import ProposalStore, ProposalSettings
from .spice import SpiceRunInput, generate_netlist
from .spec_models import Sha256


MAX_SCENARIO_BYTES = 8 * 1024 * 1024
TERMINAL = {"completed", "failed", "cancelled"}


class ProposalSpiceRequest(DcpModel):
    client_request_id: uuid.UUID
    expected_revision_id: uuid.UUID
    payload_sha256: Sha256
    scenario_id: uuid.UUID
    run: SpiceRunInput


class ProposalSpiceJobEvidence(DcpModel):
    phase: Literal["baseline", "proposed", "post_commit"]
    job_id: uuid.UUID
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    error_code: Annotated[str, Field(max_length=64)] | None
    input_sha256: Sha256
    target_snapshot_sha256: Sha256
    target_revision_id: uuid.UUID | None
    cache_hit: bool
    compute_milliseconds: Annotated[int, Field(strict=True, ge=0)]
    usage_uncertain_seconds: Annotated[int, Field(strict=True, ge=0)]
    artifact_sha256: Sha256 | None
    summary: dict


class ProposalSpiceComparison(DcpModel):
    schema_: Literal["proposal_spice_comparison/1"] = Field(alias="schema", default="proposal_spice_comparison/1")
    phase: Literal["preview"]
    pair_id: uuid.UUID
    proposal_id: uuid.UUID
    payload_sha256: Sha256
    board_id: uuid.UUID
    base_revision_id: uuid.UUID
    base_sha256: Sha256
    preview_sha256: Sha256
    scenario_id: uuid.UUID
    scenario_sha256: Sha256
    scenario_name: Annotated[str, Field(min_length=1, max_length=120)]
    input_provenance: Literal["user_supplied_unverified"] = "user_supplied_unverified"
    run: SpiceRunInput
    baseline: ProposalSpiceJobEvidence
    proposed: ProposalSpiceJobEvidence

    @classmethod
    def verify_pair(cls, value):
        pair = cls.model_validate(value)
        if pair.baseline.phase != "baseline" or pair.proposed.phase != "proposed":
            raise ValueError("SPICE comparison phases are reversed or incomplete")
        if pair.baseline.status not in TERMINAL or pair.proposed.status not in TERMINAL:
            raise ValueError("SPICE comparison cannot be frozen before both solver jobs terminate")
        if pair.baseline.target_snapshot_sha256 != pair.base_sha256 or pair.proposed.target_snapshot_sha256 != pair.preview_sha256:
            raise ValueError("SPICE comparison snapshot provenance differs")
        return pair


class ProposalSpicePostCommit(DcpModel):
    schema_: Literal["proposal_spice_post_commit/1"] = Field(alias="schema", default="proposal_spice_post_commit/1")
    phase: Literal["post_commit"]
    pair_id: uuid.UUID
    proposal_id: uuid.UUID
    transaction_id: uuid.UUID
    committed_revision_id: uuid.UUID
    committed_sha256: Sha256
    approved_comparison_sha256: Sha256
    source_scenario_id: uuid.UUID
    source_scenario_sha256: Sha256
    result: ProposalSpiceJobEvidence

    @classmethod
    def verify_pair(cls, value):
        result = cls.model_validate(value)
        if result.result.status not in TERMINAL:
            raise ValueError("Post-commit SPICE evidence cannot be frozen before solver completion")
        if result.result.phase != "post_commit" or result.result.target_revision_id != result.committed_revision_id or result.result.target_snapshot_sha256 != result.committed_sha256:
            raise ValueError("Post-commit SPICE result is not bound to the saved revision")
        return result


class ProposalSpiceRead(DcpModel):
    schema_: Literal["proposal_spice_read/1"] = Field(alias="schema",default="proposal_spice_read/1")
    proposal_id: uuid.UUID
    payload_sha256: Sha256
    pair_id: uuid.UUID
    phase: Literal["baseline","proposed","post_commit"]
    status: Literal["pending","running","completed","failed","cancelled"]
    error_code: Annotated[str,Field(max_length=64)] | None
    scenario_id: uuid.UUID
    scenario_sha256: Sha256
    run: SpiceRunInput
    target_snapshot_sha256: Sha256
    target_revision_id: uuid.UUID | None
    input_sha256: Sha256
    result_sha256: Sha256 | None
    artifact_sha256: Sha256 | None
    cache_hit: bool
    compute_milliseconds: Annotated[int,Field(strict=True,ge=0)]
    usage_uncertain_seconds: Annotated[int,Field(strict=True,ge=0)]
    summary: dict
    offset: Annotated[int,Field(strict=True,ge=0)]
    total_signals: Annotated[int,Field(strict=True,ge=0)]
    page_complete: bool
    next_cursor: Annotated[str,Field(strict=True,max_length=2048)] | None

    @model_validator(mode="after")
    def exact_page_and_target(self):
        if (self.phase in {"baseline","post_commit"}) != (self.target_revision_id is not None):
            raise ValueError("SPICE phase differs from its exact saved-revision target")
        signals=self.summary.get("signals")
        if not isinstance(signals,list) or self.offset+len(signals)>self.total_signals:
            raise ValueError("SPICE signal page is malformed")
        complete=self.offset+len(signals)==self.total_signals
        if self.page_complete!=complete or (self.next_cursor is None)!=complete:
            raise ValueError("SPICE signal cursor differs from the returned page")
        return self


class ProposalSpicePairView(DcpModel):
    schema_: Literal["proposal_spice_pair/1"] = Field(alias="schema", default="proposal_spice_pair/1")
    pair_id: uuid.UUID
    proposal_id: uuid.UUID
    client_request_id: uuid.UUID
    payload_sha256: Sha256
    request_sha256: Sha256
    scenario_id: uuid.UUID
    scenario_sha256: Sha256
    run: SpiceRunInput
    created_at: datetime
    preview_status: Literal["pending", "running", "completed", "failed", "cancelled"]
    baseline: ProposalSpiceJobEvidence
    proposed: ProposalSpiceJobEvidence
    preview_evidence: ProposalSpiceComparison | None
    preview_result_sha256: Sha256 | None
    post_commit: ProposalSpiceJobEvidence | None
    post_commit_evidence: ProposalSpicePostCommit | None
    post_result_sha256: Sha256 | None


class ProposalSpicePairsPage(DcpModel):
    schema_: Literal["proposal_spice_pairs/1"] = Field(alias="schema", default="proposal_spice_pairs/1")
    proposal_id: uuid.UUID
    payload_sha256: Sha256
    max_pairs: Annotated[int,Field(strict=True,ge=1,le=8)]
    pairs: Annotated[list[ProposalSpicePairView],Field(max_length=8)]


def _job_evidence(db, job, phase=None):
    artifact = db.get(AnalysisArtifact, job.artifact_id) if job.artifact_id else None
    return ProposalSpiceJobEvidence(phase=phase or job.proposal_phase, job_id=job.job_id, status=job.status,
        error_code=job.error_code, input_sha256=job.input_sha256, target_snapshot_sha256=job.target_snapshot_sha256,
        target_revision_id=job.target_revision_id, cache_hit=job.cache_hit, compute_milliseconds=job.compute_milliseconds,
        usage_uncertain_seconds=job.uncertain_seconds,
        artifact_sha256=artifact.sha256 if artifact and db.scalar(select(AnalysisArtifact.artifact_id).where(AnalysisArtifact.artifact_id==artifact.artifact_id,artifact_usable())) else None,
        summary=job.summary or {})


def _preview_value(db, pair, baseline, proposed):
    scenario = db.get(AssistantScenario, pair.scenario_id)
    if scenario is None:
        raise ValueError("Saved source scenario is unavailable")
    try:
        scenario_inputs = ScenarioInput.model_validate(scenario.inputs)
    except ValueError:
        raise ValueError("Saved source scenario is invalid") from None
    if scenario.board_revision_id != pair.base_revision_id or scenario.input_sha256 != scenario_digest(scenario_inputs) or scenario.input_sha256 != pair.scenario_sha256:
        raise ValueError("Saved source scenario changed after admission")
    revision = db.get(PcbBoardRevision, pair.base_revision_id)
    if revision is None:
        raise ValueError("Saved source revision is unavailable")
    return ProposalSpiceComparison.verify_pair({
        "schema":"proposal_spice_comparison/1", "phase":"preview", "pair_id":str(pair.pair_id),
        "proposal_id":str(pair.proposal_id), "payload_sha256":pair.payload_sha256, "board_id":str(pair.board_id),
        "base_revision_id":str(pair.base_revision_id), "base_sha256":pair.base_sha256, "preview_sha256":pair.preview_sha256,
        "scenario_id":str(pair.scenario_id), "scenario_sha256":pair.scenario_sha256, "scenario_name":scenario_inputs.name,
        "run":pair.run, "baseline":_job_evidence(db,baseline,"baseline").model_dump(mode="json"),
        "proposed":_job_evidence(db,proposed,"proposed").model_dump(mode="json")})


def _post_value(db, pair, job):
    transaction = db.scalar(select(AssistantEditTransaction).where(AssistantEditTransaction.proposal_id==pair.proposal_id))
    if transaction is None or pair.preview_result_sha256 is None:
        raise ValueError("Committed comparison provenance is unavailable")
    return ProposalSpicePostCommit.verify_pair({
        "schema":"proposal_spice_post_commit/1", "phase":"post_commit", "pair_id":str(pair.pair_id),
        "proposal_id":str(pair.proposal_id), "transaction_id":str(transaction.transaction_id),
        "committed_revision_id":str(transaction.committed_revision_id), "committed_sha256":transaction.committed_sha256,
        "approved_comparison_sha256":pair.preview_result_sha256, "source_scenario_id":str(pair.scenario_id),
        "source_scenario_sha256":pair.scenario_sha256, "result":_job_evidence(db,job,"post_commit").model_dump(mode="json")})


def _evidence_hash(value):
    return content_hash(value.model_dump(mode="json"))


def refresh_result(db, pair_id):
    """Freeze a comparison only after both actual solver jobs reach terminal states."""
    pair = db.scalar(select(AssistantProposalSpicePair).options(undefer(AssistantProposalSpicePair.preview_result_json)).where(
        AssistantProposalSpicePair.pair_id==pair_id).with_for_update())
    if pair is None or pair.preview_result_json is not None:
        return False
    jobs = {job.job_id:job for job in db.scalars(select(AnalysisJob).where(AnalysisJob.job_id.in_([pair.baseline_job_id,pair.proposed_job_id])))}
    baseline, proposed = jobs.get(pair.baseline_job_id), jobs.get(pair.proposed_job_id)
    if baseline is None or proposed is None or baseline.status not in TERMINAL or proposed.status not in TERMINAL:
        return False
    proposal = db.get(AssistantEditProposal,pair.proposal_id)
    if proposal is None or proposal.payload_json is None or proposal.expires_at<=now():
        return False
    from .proposal_store import ProposalStore
    store=ProposalStore(db)
    try:store.artifact(proposal,now())
    except HTTPException:return False
    value=_preview_value(db,pair,baseline,proposed)
    raw=canonical_json(value.model_dump(mode="json",by_alias=True))
    if len(raw.encode("utf-8"))>1024*1024:raise ValueError("Paired SPICE summary exceeds its bounded evidence size")
    pair.preview_result_json,pair.preview_result_sha256,pair.preview_result_bytes=raw,hashlib.sha256(raw.encode("utf-8")).hexdigest(),len(raw.encode("utf-8"))
    db.flush()
    return True


def refresh_post_result(db, pair_id):
    pair=db.scalar(select(AssistantProposalSpicePair).options(undefer(AssistantProposalSpicePair.post_result_json)).where(
        AssistantProposalSpicePair.pair_id==pair_id).with_for_update())
    if pair is None or pair.post_commit_job_id is None or pair.post_result_json is not None:return False
    job=db.get(AnalysisJob,pair.post_commit_job_id)
    if job is None or job.status not in TERMINAL:return False
    value=_post_value(db,pair,job)
    raw=canonical_json(value.model_dump(mode="json",by_alias=True))
    if len(raw.encode("utf-8"))>1024*1024:raise ValueError("Post-commit SPICE evidence exceeds its bounded size")
    pair.post_result_json,pair.post_result_sha256,pair.post_result_bytes=raw,hashlib.sha256(raw.encode("utf-8")).hexdigest(),len(raw.encode("utf-8"))
    db.flush()
    return True


def _checked_result(raw, size, sha, model):
    if raw is None:return None
    encoded=raw.encode("utf-8")
    if len(encoded)!=size or hashlib.sha256(encoded).hexdigest()!=sha:
        raise HTTPException(500,"Proposal SPICE evidence failed its immutable integrity check")
    try:return model.model_validate_json(encoded)
    except ValueError:raise HTTPException(500,"Proposal SPICE evidence failed its closed contract") from None


def pair_view(db,pair):
    baseline=db.get(AnalysisJob,pair.baseline_job_id);proposed=db.get(AnalysisJob,pair.proposed_job_id)
    if baseline is None or proposed is None:raise HTTPException(500,"Proposal SPICE jobs failed their pair binding")
    statuses=(baseline.status,proposed.status)
    if any(status=="failed" for status in statuses):status="failed"
    elif any(value=="cancelled" for value in statuses):status="cancelled"
    elif all(value=="completed" for value in statuses):status="completed"
    elif any(value=="running" for value in statuses):status="running"
    else:status="pending"
    post=db.get(AnalysisJob,pair.post_commit_job_id) if pair.post_commit_job_id else None
    preview=_checked_result(pair.preview_result_json,pair.preview_result_bytes,pair.preview_result_sha256,ProposalSpiceComparison)
    post_result=_checked_result(pair.post_result_json,pair.post_result_bytes,pair.post_result_sha256,ProposalSpicePostCommit)
    if status in TERMINAL and preview is None:raise HTTPException(500,"Terminal paired solver jobs have no immutable comparison evidence")
    if post is not None and post.status in TERMINAL and post_result is None:raise HTTPException(500,"Terminal post-commit solver job has no immutable evidence")
    return ProposalSpicePairView(schema="proposal_spice_pair/1",pair_id=pair.pair_id,proposal_id=pair.proposal_id,
        client_request_id=pair.client_request_id,payload_sha256=pair.payload_sha256,request_sha256=pair.request_sha256,
        scenario_id=pair.scenario_id,scenario_sha256=pair.scenario_sha256,run=pair.run,created_at=pair.created_at,
        preview_status=status,baseline=_job_evidence(db,baseline,"baseline"),proposed=_job_evidence(db,proposed,"proposed"),
        preview_evidence=preview,preview_result_sha256=pair.preview_result_sha256,
        post_commit=_job_evidence(db,post,"post_commit") if post else None,post_commit_evidence=post_result,post_result_sha256=pair.post_result_sha256)


def _lock_pair_evidence(query):
    """Keep job status and its paired immutable summary on one row version."""
    return query.options(undefer(AssistantProposalSpicePair.preview_result_json),
        undefer(AssistantProposalSpicePair.post_result_json)).with_for_update(
        of=AssistantProposalSpicePair).execution_options(populate_existing=True)


class ProposalSpiceStore:
    def __init__(self,db,analysis_config=None,proposal_config=None):
        self.db=db;self.analysis=analysis_config or AnalysisSettings.from_environment();self.proposals=ProposalStore(db,proposal_config)

    def owned_pair(self,pair_id,user,*,lock=False):
        query=select(AssistantProposalSpicePair).join(AssistantEditProposal,AssistantEditProposal.proposal_id==AssistantProposalSpicePair.proposal_id).join(
            Project,Project.project_id==AssistantProposalSpicePair.project_id).where(AssistantProposalSpicePair.pair_id==pair_id,
            AssistantProposalSpicePair.owner_user_id==user,AssistantEditProposal.owner_user_id==user,Project.owner_user_id==user)
        query=query.options(undefer(AssistantProposalSpicePair.preview_result_json),undefer(AssistantProposalSpicePair.post_result_json))
        if lock:query=_lock_pair_evidence(query)
        pair=self.db.scalar(query)
        if pair is None:raise HTTPException(404,"Proposal SPICE comparison not found")
        proposal=self.proposals.owned(pair.proposal_id,user,body=True)
        if proposal.payload_json is None or proposal.payload_sha256!=pair.payload_sha256:
            raise HTTPException(410,{"code":"proposal_source_unavailable"})
        try:self.proposals.artifact(proposal,self.proposals.clock())
        except HTTPException:raise
        return pair

    def list(self,proposal_id,user):
        proposal=self.proposals.owned(proposal_id,user,body=True)
        self.proposals.artifact(proposal,self.proposals.clock())
        query=select(AssistantProposalSpicePair).where(AssistantProposalSpicePair.proposal_id==proposal_id,
            AssistantProposalSpicePair.owner_user_id==user).order_by(AssistantProposalSpicePair.created_at,AssistantProposalSpicePair.pair_id)
        rows=list(self.db.scalars(_lock_pair_evidence(query)))
        cap=min(self.proposals.policy.max_spice_pairs_per_draft,self.analysis.user_active_jobs,self.analysis.project_active_jobs)
        return ProposalSpicePairsPage(schema="proposal_spice_pairs/1",proposal_id=proposal_id,payload_sha256=proposal.payload_sha256,max_pairs=cap,
            pairs=[pair_view(self.db,row) for row in rows])

    def committed_list(self,transaction, audit_json):
        """Return retained comparisons only when they match the immutable transaction audit."""
        try:
            audit=json.loads(audit_json)
            approved=audit["proposal_spice_comparisons"]
            acknowledgements=audit["spice_acknowledgements"]
            payload_sha256=audit["payload_sha256"]
            if not isinstance(approved,list) or not isinstance(acknowledgements,list) or len(approved)>8:
                raise ValueError()
            if any(not isinstance(value,dict) for value in approved) or len({value.get("pair_id") for value in approved})!=len(approved):
                raise ValueError()
        except (ValueError,KeyError,TypeError):
            raise HTTPException(500,"Committed SPICE audit failed its closed binding") from None
        query=select(AssistantProposalSpicePair).where(
            AssistantProposalSpicePair.proposal_id==transaction.proposal_id,
            AssistantProposalSpicePair.owner_user_id==transaction.owner_user_id).order_by(
            AssistantProposalSpicePair.created_at,AssistantProposalSpicePair.pair_id)
        rows=list(self.db.scalars(_lock_pair_evidence(query)))
        if len(rows)!=len(approved) or [row.preview_result_sha256 for row in rows]!=acknowledgements:
            raise HTTPException(500,"Committed SPICE comparisons do not match their approved audit")
        results=[]
        for row,expected in zip(rows,approved,strict=True):
            view=pair_view(self.db,row)
            actual=view.preview_evidence.model_dump(mode="json",by_alias=True) if view.preview_evidence else None
            if (row.payload_sha256!=payload_sha256 or row.post_commit_job_id is None or actual is None or
                content_hash(actual)!=row.preview_result_sha256 or actual!=expected):
                raise HTTPException(500,"Committed SPICE evidence failed its transaction binding")
            results.append(view)
        cap=min(self.proposals.policy.max_spice_pairs_per_draft,self.analysis.user_active_jobs,self.analysis.project_active_jobs)
        return ProposalSpicePairsPage(schema="proposal_spice_pairs/1",proposal_id=transaction.proposal_id,
            payload_sha256=payload_sha256,max_pairs=cap,pairs=results)

    def create(self,proposal_id,user,body:ProposalSpiceRequest):
        body=ProposalSpiceRequest.model_validate(body.model_dump(mode="python",warnings=False))
        request_hash=digest({"proposal_id":str(proposal_id),**body.model_dump(mode="json")})
        existing=self.db.scalar(_lock_pair_evidence(select(AssistantProposalSpicePair).where(AssistantProposalSpicePair.owner_user_id==user,
            AssistantProposalSpicePair.client_request_id==body.client_request_id)))
        if existing:
            if existing.proposal_id!=proposal_id or existing.request_sha256!=request_hash:raise HTTPException(409,"SPICE request ID was used for different input")
            return pair_view(self.db,existing)
        proposal=self.proposals.owned(proposal_id,user,body=True,lock=True)
        if body.expected_revision_id!=proposal.base_revision_id or body.payload_sha256!=proposal.payload_sha256:
            raise HTTPException(409,"SPICE comparison must bind the exact proposal preview and base revision")
        self.proposals.artifact(proposal,self.proposals.clock())
        board=self.db.scalar(select(PcbBoard).where(PcbBoard.board_id==proposal.board_id).with_for_update())
        if board is None:raise HTTPException(404,"Board not found")
        head=self.proposals.service.revision_for_board(board)
        if head is None or head.revision_id!=proposal.base_revision_id:
            raise HTTPException(409,{"code":"stale_revision","current_revision_id":str(head.revision_id) if head else None})
        previous=self.db.scalar(_lock_pair_evidence(select(AssistantProposalSpicePair).where(AssistantProposalSpicePair.owner_user_id==user,
            AssistantProposalSpicePair.client_request_id==body.client_request_id)))
        if previous:
            if previous.proposal_id!=proposal_id or previous.request_sha256!=request_hash:raise HTTPException(409,"SPICE request ID was used for different input")
            return pair_view(self.db,previous)
        open_pairs=self.db.scalar(select(func.count()).select_from(AssistantProposalSpicePair).where(AssistantProposalSpicePair.proposal_id==proposal_id))
        cap=min(self.proposals.policy.max_spice_pairs_per_draft,self.analysis.user_active_jobs,self.analysis.project_active_jobs)
        if open_pairs>=cap:raise HTTPException(429,"Proposal SPICE comparison limit reached",headers={"Retry-After":"60"})
        artifact=json.loads(self.proposals.artifact(proposal,self.proposals.clock()))
        base_revision=self.db.get(PcbBoardRevision,proposal.base_revision_id)
        if base_revision is None:raise HTTPException(409,"Proposal base revision is unavailable")
        base=from_payload(base_revision.canonical_payload)
        base_payload=to_payload(base)
        if content_hash(base_payload)!=proposal.base_sha256:raise HTTPException(500,"Proposal base snapshot failed integrity checks")
        try:
            operations=validate_prepared(artifact["prepared_operations"])
            replayed,_,_=self.proposals.service.preview(board,proposal.base_revision_id,operations)
            preview_payload=to_payload(replayed)
            if content_hash(preview_payload)!=proposal.preview_sha256 or preview_payload!=artifact["preview"]:
                raise ValueError("Proposal preview could not be reproduced from its exact canonical operations")
            preview=from_payload(preview_payload)
        except (KeyError,TypeError,ValueError) as error:raise HTTPException(409,"Proposal preview failed canonical replay") from error
        scenario_row=self.db.scalar(select(AssistantScenario).join(PcbBoardRevision, PcbBoardRevision.revision_id==AssistantScenario.board_revision_id).where(
            AssistantScenario.scenario_id==body.scenario_id,AssistantScenario.owner_user_id==user,
            AssistantScenario.board_revision_id==proposal.base_revision_id,PcbBoardRevision.board_id==proposal.board_id))
        if scenario_row is None:raise HTTPException(404,"SPICE scenario not found for the exact saved proposal base")
        try:scenario=ScenarioInput.model_validate(scenario_row.inputs)
        except ValueError:raise HTTPException(409,"Saved SPICE scenario failed its immutable contract") from None
        if scenario_row.input_sha256!=scenario_digest(scenario):raise HTTPException(409,"Saved SPICE scenario failed its persisted digest check")
        if scenario.spice is None:raise HTTPException(422,"Saved scenario has no explicit SPICE model and coverage bindings")
        scenario_json=canonical_json(scenario.model_dump(mode="json"))
        if len(scenario_json.encode("utf-8"))>MAX_SCENARIO_BYTES:raise HTTPException(413,"Selected SPICE scenario exceeds the bounded solver input")
        try:
            base_circuit=generate_netlist(base,scenario.spice,body.run)
            proposed_circuit=generate_netlist(preview,scenario.spice,body.run)
        except ValueError as error:raise HTTPException(422,{"code":"spice_prerequisite_failed","message":str(error)}) from None
        day=now().date();reservation=(self.analysis.limits.wall_seconds+2)*self.analysis.max_attempts
        AnalysisStore(self.db,self.analysis)._reserve(user,proposal.project_id,day,reservation*2)
        active_by_scope={}
        for field,value,cap in ((AnalysisJob.owner_user_id,user,self.analysis.user_active_jobs),(AnalysisJob.project_id,proposal.project_id,self.analysis.project_active_jobs)):
            count=self.db.scalar(select(func.count()).select_from(AnalysisJob).where(field==value,AnalysisJob.status.in_(ACTIVE)))
            if count+2>cap:raise HTTPException(429,{"code":"analysis_concurrency_limit","required_slots":2},headers={"Retry-After":"10"})
            active_by_scope[field.key]=count
        pending_bytes=self.db.scalar(select(func.coalesce(func.sum(AnalysisArtifact.size_bytes),0)).where(
            AnalysisArtifact.project_id==proposal.project_id,AnalysisArtifact.pending_payload.is_not(None)))
        if pending_bytes+(active_by_scope["project_id"]+2)*self.analysis.artifact_max_bytes>self.analysis.project_pending_bytes:
            raise HTTPException(503,{"code":"analysis_archive_backpressure"},headers={"Retry-After":"30"})
        pair_id=uuid.uuid4()
        baseline_id=uuid.uuid5(pair_id,"baseline");proposed_id=uuid.uuid5(pair_id,"proposed")
        base_sha,preview_sha=proposal.base_sha256,proposal.preview_sha256
        run_json=body.run.model_dump(mode="json")
        self.db.add(AssistantProposalSpicePair(pair_id=pair_id,proposal_id=proposal_id,owner_user_id=user,project_id=proposal.project_id,
            board_id=proposal.board_id,base_revision_id=proposal.base_revision_id,scenario_id=body.scenario_id,client_request_id=body.client_request_id,
            request_sha256=request_hash,payload_sha256=proposal.payload_sha256,base_sha256=base_sha,preview_sha256=preview_sha,
            scenario_sha256=scenario_digest(scenario),run=run_json,baseline_job_id=baseline_id,proposed_job_id=proposed_id,created_at=self.proposals.clock()))
        self.db.flush()
        for phase,job_id,run_circuit,snapshot_sha,target_revision in (
            ("baseline",baseline_id,base_circuit,base_sha,proposal.base_revision_id),
            ("proposed",proposed_id,proposed_circuit,preview_sha,None)):
            input_sha=analysis_input_digest(proposal.base_revision_id,scenario,body.run,run_circuit,
                target_snapshot_sha256=snapshot_sha,target_revision_id=target_revision,phase=phase)
            job=AnalysisJob(job_id=job_id,board_revision_id=proposal.base_revision_id,target_revision_id=target_revision,
                proposal_pair_id=pair_id,proposal_phase=phase,target_snapshot_sha256=snapshot_sha,
                scenario_id=body.scenario_id,project_id=proposal.project_id,owner_user_id=user,
                client_request_id=uuid.uuid5(pair_id,phase),assistant_message_id=None,
                request_hash=digest({"pair_id":str(pair_id),"phase":phase,"request_sha256":request_hash}),input_sha256=input_sha,
                request={"run":run_json,"max_attempts":self.analysis.max_attempts},limits=self.analysis.limits.model_dump(mode="json"),
                status="pending",cancel_requested=False,attempts=0,cache_hit=False,summary={},compute_milliseconds=0,uncertain_seconds=0,
                quota_day=day,reserved_seconds=reservation,event_sequence=0)
            self.db.add(job);self.db.flush();AnalysisStore(self.db,self.analysis).publish(job,"queued",{"rev":proposal.base_revision,"phase":phase,"pair_id":str(pair_id)})
        try:self.db.commit()
        except IntegrityError as error:
            self.db.rollback()
            existing=self.db.scalar(select(AssistantProposalSpicePair).where(AssistantProposalSpicePair.owner_user_id==user,AssistantProposalSpicePair.client_request_id==body.client_request_id))
            if existing and existing.proposal_id==proposal_id and existing.request_sha256==request_hash:return pair_view(self.db,existing)
            raise HTTPException(409,"SPICE request could not be admitted with this idempotency key") from error
        pair=self.db.scalar(_lock_pair_evidence(select(AssistantProposalSpicePair).where(AssistantProposalSpicePair.pair_id==pair_id)))
        if pair is None:raise HTTPException(500,"Admitted proposal SPICE comparison was not retained")
        return pair_view(self.db,pair)

    def cancel(self,pair_id,user,proposal_id=None):
        # Match the worker's job-then-pair lock order. Locking the pair here
        # before AnalysisStore.cancel locks its jobs could deadlock with a
        # finishing worker that holds a job while sealing the pair evidence.
        pair=self.owned_pair(pair_id,user)
        if proposal_id is not None and pair.proposal_id!=proposal_id:raise HTTPException(404,"Proposal SPICE comparison not found")
        store=AnalysisStore(self.db,self.analysis)
        store.cancel(pair.baseline_job_id,user)
        self.db.commit()
        current=self.db.scalar(_lock_pair_evidence(select(AssistantProposalSpicePair).where(
            AssistantProposalSpicePair.pair_id==pair_id,AssistantProposalSpicePair.proposal_id==pair.proposal_id,
            AssistantProposalSpicePair.owner_user_id==user)))
        if current is None:raise HTTPException(404,"Proposal SPICE comparison not found")
        return pair_view(self.db,current)

    def acknowledgeable(self,proposal_id,user):
        query=select(AssistantProposalSpicePair).where(AssistantProposalSpicePair.proposal_id==proposal_id,
            AssistantProposalSpicePair.owner_user_id==user).order_by(AssistantProposalSpicePair.created_at,AssistantProposalSpicePair.pair_id)
        rows=list(self.db.scalars(_lock_pair_evidence(query)))
        if any(row.preview_result_json is None for row in rows):
            raise HTTPException(409,{"code":"proposal_spice_pending","message":"Wait for all requested paired SPICE runs to reach a terminal state"})
        for row in rows:pair_view(self.db,row)
        return [row.preview_result_sha256 for row in rows]

    def enqueue_post_commit(self,pair,transaction):
        """Stage one new solver job for the actual committed revision in the commit transaction."""
        if pair.post_commit_job_id is not None:
            job=self.db.get(AnalysisJob,pair.post_commit_job_id)
            if job is None:raise HTTPException(500,"Committed SPICE job is missing")
            return job
        if pair.preview_result_json is None or pair.preview_result_sha256 is None:
            raise HTTPException(409,"A completed, reviewed SPICE comparison is required before commit")
        try:
            audit=json.loads(transaction.audit_json)
            comparisons=audit["proposal_spice_comparisons"]
            evidence=next(item for item in comparisons if item["pair_id"]==str(pair.pair_id))
            if pair.preview_result_sha256 not in audit["spice_acknowledgements"] or content_hash(evidence)!=pair.preview_result_sha256:
                raise ValueError()
        except (ValueError,KeyError,TypeError,StopIteration):
            raise HTTPException(409,"Approved SPICE comparison failed its committed audit binding") from None
        source=self.db.get(AssistantScenario,pair.scenario_id)
        revision=self.db.get(PcbBoardRevision,transaction.committed_revision_id)
        if source is None or source.board_revision_id!=pair.base_revision_id or revision is None or revision.board_id!=pair.board_id:
            raise HTTPException(409,"Post-commit SPICE source or saved revision is unavailable")
        try:
            scenario=ScenarioInput.model_validate(source.inputs)
            if source.input_sha256!=scenario_digest(scenario) or scenario.spice is None or scenario_digest(scenario)!=pair.scenario_sha256:raise ValueError()
            board=from_payload(revision.canonical_payload)
            if content_hash(to_payload(board))!=transaction.committed_sha256:raise ValueError()
            run=SpiceRunInput.model_validate(pair.run)
            generated=generate_netlist(board,scenario.spice,run)
        except (ValueError,TypeError):raise HTTPException(409,"Committed snapshot cannot reproduce the approved explicit SPICE model") from None
        store=AnalysisStore(self.db,self.analysis);day=now().date();reservation=(self.analysis.limits.wall_seconds+2)*self.analysis.max_attempts
        store._reserve(pair.owner_user_id,pair.project_id,day,reservation)
        for field,value,cap in ((AnalysisJob.owner_user_id,pair.owner_user_id,self.analysis.user_active_jobs),(AnalysisJob.project_id,pair.project_id,self.analysis.project_active_jobs)):
            count=self.db.scalar(select(func.count()).select_from(AnalysisJob).where(field==value,AnalysisJob.status.in_(ACTIVE)))
            if count+1>cap:raise HTTPException(429,{"code":"analysis_concurrency_limit","required_slots":1},headers={"Retry-After":"10"})
        pending_bytes=self.db.scalar(select(func.coalesce(func.sum(AnalysisArtifact.size_bytes),0)).where(
            AnalysisArtifact.project_id==pair.project_id,AnalysisArtifact.pending_payload.is_not(None)))
        if pending_bytes+self.analysis.artifact_max_bytes>self.analysis.project_pending_bytes:
            raise HTTPException(503,{"code":"analysis_archive_backpressure"},headers={"Retry-After":"30"})
        job_id=uuid.uuid5(pair.pair_id,"post_commit")
        client_id=uuid.uuid5(pair.pair_id,"post_commit")
        input_sha=analysis_input_digest(pair.base_revision_id,scenario,run,generated,target_snapshot_sha256=transaction.committed_sha256,
            target_revision_id=transaction.committed_revision_id,phase="post_commit")
        job=AnalysisJob(job_id=job_id,board_revision_id=pair.base_revision_id,target_revision_id=transaction.committed_revision_id,
            proposal_pair_id=pair.pair_id,proposal_phase="post_commit",target_snapshot_sha256=transaction.committed_sha256,
            scenario_id=pair.scenario_id,project_id=pair.project_id,owner_user_id=pair.owner_user_id,client_request_id=client_id,
            assistant_message_id=None,request_hash=digest({"pair_id":str(pair.pair_id),"phase":"post_commit","transaction_id":str(transaction.transaction_id)}),
            input_sha256=input_sha,request={"run":run.model_dump(mode="json"),"max_attempts":self.analysis.max_attempts},
            limits=self.analysis.limits.model_dump(mode="json"),status="pending",cancel_requested=False,attempts=0,cache_hit=False,
            summary={},compute_milliseconds=0,uncertain_seconds=0,quota_day=day,reserved_seconds=reservation,event_sequence=0)
        self.db.add(job);self.db.flush();pair.post_commit_job_id=job_id
        store.publish(job,"queued",{"rev":transaction.committed_revision,"phase":"post_commit","pair_id":str(pair.pair_id)})
        self.db.flush()
        return job
