"""Durable leased post-commit checks; preview results are never substituted."""
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Annotated
import uuid

from fastapi import HTTPException
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import undefer

from server.models import AssistantEditPostCheck, AssistantEditTransaction, PcbBoardRevision
from server.domain.board_changes import canonical_json
from server.domain.validation_provenance import validation_engine_fingerprint
from server.domain.validation import ValidationCategory, ValidationReport
from .dcp import DcpModel
from .spec_models import Sha256
from typing import Literal
from .proposal_analysis_contracts import PostCommitAnalysis, PreviewAnalysis, validate_analysis_requests
from .proposal_analysis_engine import analysis_engine_fingerprint


class CheckedRule(DcpModel):
    rule_id: Annotated[str,Field(min_length=1,max_length=160)]
    category: ValidationCategory


class AnalysisNotRun(DcpModel):
    analysis: Literal["spice","thermal"]
    reason: Annotated[str,Field(min_length=1,max_length=160)]


class PostCheckArtifact(DcpModel):
    schema_: Literal["edit_post_checks/1"] = Field(alias="schema",default="edit_post_checks/1")
    phase: Literal["post_commit"]
    transaction_id: uuid.UUID
    revision_id: uuid.UUID
    board_id: uuid.UUID
    revision: Annotated[int,Field(strict=True,ge=2)]
    board_sha256: Sha256
    engine: Literal["canonical_editor/1"]
    engine_sha256: Sha256
    rules: Annotated[list[CheckedRule],Field(min_length=1,max_length=100)]
    report: ValidationReport
    is_valid: StrictBool
    not_run: Annotated[list[AnalysisNotRun],Field(min_length=2,max_length=2)]
    bound_analyses: Annotated[list[PostCommitAnalysis],Field(max_length=16)] = Field(default_factory=list)

    @model_validator(mode="after")
    def exact_report_binding(self):
        if self.report.board_id!=self.board_id or self.report.revision!=self.revision or self.report.is_valid!=self.is_valid:
            raise ValueError("Post-check report/result binding differs")
        if {item.analysis for item in self.not_run}!={"spice","thermal"}:
            raise ValueError("Missing explicit unexecuted analysis")
        validate_analysis_requests([value.request for value in self.bound_analyses])
        for value in self.bound_analyses:
            if value.source.board_id!=self.board_id or value.source.source_revision+1!=self.revision or value.evaluation.board_sha256!=self.board_sha256:
                raise ValueError("Bound analysis belongs to another committed snapshot")
        return self


class PostCheckSettings(DcpModel):
    timeout_seconds: Annotated[int,Field(strict=True,ge=5,le=600)] = 60
    memory_mib: Annotated[int,Field(strict=True,ge=128,le=1024)] = 512
    max_attempts: Annotated[int,Field(strict=True,ge=1,le=10)] = 3
    poll_seconds: Annotated[int,Field(strict=True,ge=1,le=60)] = 2

    @classmethod
    def from_environment(cls):
        prefix="ASSISTANT_POSTCHECK_"
        return cls(**{key:int(os.environ[prefix+key.upper()]) for key in cls.model_fields if prefix+key.upper() in os.environ})


class CheckFailure(Exception):
    def __init__(self,code,permanent=False):
        self.code,self.permanent=code,permanent
        super().__init__(code)


def claim(db,policy,identifier=None):
    now=db.scalar(select(func.clock_timestamp()))
    table=AssistantEditPostCheck
    query=select(table).where(or_((table.status=="pending")&(table.next_run_at<=now),(table.status=="running")&(table.lease_expires_at<=now)))
    if identifier is not None:query=query.where(table.transaction_id==identifier)
    row=db.scalar(query.order_by(table.next_run_at,table.transaction_id).limit(1).with_for_update(skip_locked=True))
    if row is None:
        db.rollback()
        return None
    if row.attempts>=policy.max_attempts:
        row.status,row.finished_at,row.error_code="failed",now,"worker_lost" if row.status=="running" else "attempt_limit"
        row.lease_token,row.lease_expires_at=None,None
        db.commit()
        return {"terminalized":True}
    row.status,row.attempts,row.lease_token,row.lease_expires_at="running",row.attempts+1,uuid.uuid4(),now+timedelta(seconds=policy.timeout_seconds+30)
    task={"schema":"edit_post_check_input/1","transaction_id":str(row.transaction_id),"revision_id":str(row.revision_id),
        "lease_token":row.lease_token,"attempts":row.attempts}
    # Persist the attempt before loading/evaluating its immutable source. A
    # malformed source or killed process cannot create an uncounted retry loop.
    db.commit()
    transaction=db.scalar(select(AssistantEditTransaction).options(undefer(AssistantEditTransaction.audit_json)).where(AssistantEditTransaction.transaction_id==uuid.UUID(task["transaction_id"])))
    revision=db.get(PcbBoardRevision,uuid.UUID(task["revision_id"]))
    if transaction is None or revision is None:return {**task,"source_error":"source_missing"}
    try:
        audit=transaction.audit_json.encode("utf-8")
        if len(audit)!=transaction.audit_bytes or hashlib.sha256(audit).hexdigest()!=transaction.audit_sha256:
            return {**task,"source_error":"audit_integrity"}
        evidence=json.loads(audit)
        expected=evidence["preview_checks"]["engine_sha256"]
        requests=validate_analysis_requests(evidence["intent"].get("analysis_requests",[]))
        bound=[PreviewAnalysis.model_validate(value) for value in evidence["preview_checks"].get("bound_analyses",[])]
        if [value.request for value in bound]!=requests:raise ValueError("Approved analysis requests differ")
        if requests:
            from .proposal_analysis_store import load_analysis_sources
            sources=load_analysis_sources(db,transaction.board_id,transaction.owner_user_id,transaction.base_revision_id,requests)
            indexed={value.reference.scenario_id:value for value in sources}
            engines=set()
            for value in bound:
                if (value.source!=indexed[value.request.scenario_id].reference or value.baseline.board_sha256!=evidence["base_sha256"]
                    or value.proposed.board_sha256!=evidence["preview_sha256"] or value.source.source_revision+1!=transaction.committed_revision):
                    raise ValueError("Approved scenario/snapshot binding differs")
                engines.update((value.baseline.engine_sha256,value.proposed.engine_sha256))
            if len(engines)!=1:raise ValueError("Approved analysis engines differ")
            task.update(analysis_requests=[value.model_dump(mode="json") for value in requests],analysis_sources=[value.model_dump(mode="json") for value in sources],expected_analysis_engine_sha256=next(iter(engines)))
    except HTTPException:return {**task,"source_error":"analysis_source_unavailable"}
    except (ValueError,KeyError,TypeError):return {**task,"source_error":"audit_integrity"}
    task.update(committed_sha256=transaction.committed_sha256,expected_engine_sha256=expected,board=revision.canonical_payload)
    return task


def run_child(task,policy):
    if task.get("source_error"):raise CheckFailure(task["source_error"],True)
    if task["expected_engine_sha256"]!=validation_engine_fingerprint():raise CheckFailure("engine_changed",True)
    if task.get("analysis_requests") and task.get("expected_analysis_engine_sha256")!=analysis_engine_fingerprint():raise CheckFailure("analysis_engine_changed",True)
    payload={key:value for key,value in task.items() if key not in {"lease_token","attempts"}}
    raw=canonical_json(payload).encode("utf-8")
    if len(raw)>32*1024*1024:raise CheckFailure("input_limit",True)
    allowed={"PATH","SYSTEMROOT","WINDIR","TEMP","TMP","TMPDIR"}
    environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
    environment.update(PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1",OMP_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1")
    with tempfile.TemporaryDirectory(prefix="pcb-postcheck-") as directory:
        source,target=Path(directory)/"input.json",Path(directory)/"result.json"
        source.write_bytes(raw)
        command=[sys.executable,"-m","server.domain.postcheck_runner",str(source),str(target),str(policy.memory_mib),str(policy.timeout_seconds)]
        options={"creationflags":subprocess.CREATE_NO_WINDOW} if os.name=="nt" else {"start_new_session":True}
        with subprocess.Popen(command,env=environment,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**options) as process:
            try:process.wait(timeout=policy.timeout_seconds)
            except subprocess.TimeoutExpired:
                process.kill();process.wait(timeout=5)
                raise CheckFailure("postcheck_timeout") from None
        if process.returncode!=0:raise CheckFailure("output_limit" if process.returncode==3 else "evaluation_failed")
        if not target.is_file() or target.stat().st_size>16*1024*1024:raise CheckFailure("output_limit")
        result=target.read_text(encoding="utf-8")
    try:
        artifact=PostCheckArtifact.model_validate_json(result)
        requests=validate_analysis_requests(task.get("analysis_requests",[]))
        sources={value["reference"]["scenario_id"]:value["reference"] for value in task.get("analysis_sources",[])}
        if [value.request for value in artifact.bound_analyses]!=requests:raise ValueError("Post-commit analysis requests differ")
        for item in artifact.bound_analyses:
            if item.source.model_dump(mode="json")!=sources[str(item.request.scenario_id)] or item.evaluation.engine_sha256!=task["expected_analysis_engine_sha256"]:
                raise ValueError("Post-commit analysis source/engine differs")
        value=json.loads(result)
        if value["schema"]!="edit_post_checks/1" or value["phase"]!="post_commit" or value["transaction_id"]!=task["transaction_id"] or value["revision_id"]!=task["revision_id"] or value["board_sha256"]!=task["committed_sha256"] or value["engine_sha256"]!=task["expected_engine_sha256"] or value["report"]["revision"]!=task["board"]["revision"] or value["report"]["board_id"]!=task["board"]["id"]:
            raise ValueError()
    except (ValueError,KeyError,TypeError):raise CheckFailure("invalid_result") from None
    return result


def finish(db,task,policy,*,result=None,failure=None):
    now=db.scalar(select(func.clock_timestamp()))
    row=db.scalar(select(AssistantEditPostCheck).where(AssistantEditPostCheck.transaction_id==uuid.UUID(task["transaction_id"]),
        AssistantEditPostCheck.status=="running",AssistantEditPostCheck.lease_token==task["lease_token"],AssistantEditPostCheck.lease_expires_at>now).with_for_update())
    if row is None:
        db.rollback()
        return False
    row.lease_token,row.lease_expires_at=None,None
    if result is not None:
        raw=result.encode("utf-8")
        row.status,row.finished_at,row.error_code="completed",now,None
        row.result_json,row.result_bytes,row.result_sha256=result,len(raw),hashlib.sha256(raw).hexdigest()
    else:
        failure=failure or CheckFailure("evaluation_failed")
        row.error_code=failure.code
        if failure.permanent or row.attempts>=policy.max_attempts:
            row.status,row.finished_at="failed",now
        else:row.status,row.next_run_at="pending",now+timedelta(seconds=min(60,2**row.attempts))
    db.commit()
    return True


def artifact(db,transaction):
    row=db.scalar(select(AssistantEditPostCheck).options(undefer(AssistantEditPostCheck.result_json)).where(AssistantEditPostCheck.transaction_id==transaction.transaction_id))
    if row is None:raise HTTPException(404,"Post-check record not found")
    if row.status!="completed":raise HTTPException(409,{"code":"post_checks_not_completed","status":row.status})
    raw=row.result_json.encode("utf-8")
    if len(raw)!=row.result_bytes or hashlib.sha256(raw).hexdigest()!=row.result_sha256:
        raise HTTPException(500,"Post-check result failed integrity checks")
    value=json.loads(raw)
    try:PostCheckArtifact.model_validate_json(raw)
    except ValueError:raise HTTPException(500,"Post-check result failed its contract") from None
    if value.get("revision_id")!=str(transaction.committed_revision_id) or value.get("transaction_id")!=str(transaction.transaction_id) or value.get("board_sha256")!=transaction.committed_sha256:
        raise HTTPException(500,"Post-check result failed revision binding")
    return row,row.result_json
