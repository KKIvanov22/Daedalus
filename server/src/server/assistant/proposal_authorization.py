"""Explicit owner approval and atomic publication of one immutable preview."""
from dataclasses import replace
from datetime import timedelta
import base64
import hashlib
import hmac
import json
import re
from typing import Annotated, Literal
import uuid

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, SecretStr, StrictBool, WithJsonSchema, field_validator, model_validator
from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import undefer

from server.core.config import settings
from server.models import AssistantEditApproval, AssistantEditAuditEvent, AssistantEditPostCheck, AssistantEditTransaction, AssistantProposalSpicePair, PcbBoard, Project, User
from server.domain.board_changes import canonical_json, content_hash
from server.domain.inverse_transactions import make_inverse
from server.domain.serialization import to_payload
from .dcp import DcpModel
from .proposal_artifacts import preview_checks, validate_prepared
from .proposal_store import ProposalStore
from .proposal_spice import ProposalSpiceStore, pair_view
from .spec_models import Sha256
from .proposal_lineage import TransactionLineage


class ApprovalSettings(DcpModel):
    minutes: Annotated[int,Field(strict=True,ge=1,le=60)] = 5
    user_daily: Annotated[int,Field(strict=True,ge=1,le=10000)] = 128
    project_daily: Annotated[int,Field(strict=True,ge=1,le=10000)] = 64

    @classmethod
    def from_environment(cls):
        import os
        prefix="ASSISTANT_APPROVAL_"
        return cls(**{key:int(os.environ[prefix+key.upper()]) for key in cls.model_fields if prefix+key.upper() in os.environ})


class ApprovePreviewRequest(DcpModel):
    client_request_id: uuid.UUID
    expected_revision_id: uuid.UUID
    payload_sha256: Sha256
    checks_sha256: Sha256
    acknowledge_risks: Annotated[StrictBool,Field(json_schema_extra={"const":True})]
    analysis_acknowledgements: Annotated[list[Sha256],Field(max_length=16,json_schema_extra={"uniqueItems":True})] = Field(default_factory=list)
    spice_acknowledgements: Annotated[list[Sha256],Field(max_length=8,json_schema_extra={"uniqueItems":True})] = Field(default_factory=list)

    @model_validator(mode="after")
    def explicit_acknowledgement(self):
        if not self.acknowledge_risks:
            raise ValueError("Explicit acknowledgement of the preview risks/checks is required")
        return self


class ApprovalGrant(DcpModel):
    schema_: Literal["edit_approval/1"] = Field(alias="schema",default="edit_approval/1")
    approval_id: uuid.UUID
    client_request_id: uuid.UUID
    proposal_id: uuid.UUID
    board_id: uuid.UUID
    project_id: uuid.UUID
    base_revision_id: uuid.UUID
    payload_sha256: Sha256
    checks_sha256: Sha256
    inverse_sha256: Sha256
    analysis_acknowledgements: Annotated[list[Sha256],Field(max_length=16)] = Field(default_factory=list)
    spice_acknowledgements: Annotated[list[Sha256],Field(max_length=8)] = Field(default_factory=list)
    expires_at: AwareDatetime
    approval_token: Annotated[str,Field(strict=True,min_length=43,max_length=43,pattern=r"^[A-Za-z0-9_-]{43}$",repr=False)]


ApprovalCredential=Annotated[SecretStr,WithJsonSchema({"type":"string","minLength":43,"maxLength":43,"pattern":r"^[A-Za-z0-9_-]{43}$","writeOnly":True})]


def approval_token_for(approval_id: uuid.UUID) -> str:
    """Regenerate a short-lived approval credential without storing it in plaintext."""
    key = hmac.new(settings.jwt_secret_key.encode("utf-8"), b"pcb-assistant-approval-token-v1", hashlib.sha256).digest()
    token = hmac.new(key, approval_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(token).rstrip(b"=").decode("ascii")


class CommitPreviewRequest(DcpModel):
    client_request_id: uuid.UUID
    approval_id: uuid.UUID
    expected_revision_id: uuid.UUID
    payload_sha256: Sha256
    approval_token: ApprovalCredential | None = None

    @field_validator("approval_token",mode="before")
    @classmethod
    def valid_credential(cls,value):
        if value is None:return None
        raw=value.get_secret_value() if isinstance(value,SecretStr) else value
        if not isinstance(raw,str) or re.fullmatch(r"[A-Za-z0-9_-]{43}",raw) is None:
            raise ValueError("Invalid approval credential format")
        return SecretStr(raw)


class PostCheckSummary(DcpModel):
    status: Literal["pending","running","completed","failed"]
    attempts: Annotated[int,Field(strict=True,ge=0,le=10)]
    revision_id: uuid.UUID
    result_sha256: Sha256 | None
    error_code: Annotated[str,Field(max_length=64)] | None
    finished_at: AwareDatetime | None


class TransactionResult(TransactionLineage):
    schema_: Literal["edit_transaction/1"] = Field(alias="schema",default="edit_transaction/1")
    transaction_id: uuid.UUID
    proposal_id: uuid.UUID
    approval_id: uuid.UUID
    client_request_id: uuid.UUID
    project_id: uuid.UUID
    board_id: uuid.UUID
    base_revision_id: uuid.UUID
    committed_revision_id: uuid.UUID
    committed_revision: Annotated[int,Field(strict=True,ge=2)]
    committed_sha256: Sha256
    payload_sha256: Sha256
    inverse_sha256: Sha256
    audit_sha256: Sha256
    created_at: AwareDatetime
    is_current: StrictBool
    post_checks: PostCheckSummary


class TransactionPage(DcpModel):
    schema_: Literal["edit_transactions/1"] = Field(alias="schema",default="edit_transactions/1")
    board_id: uuid.UUID
    transactions: Annotated[list[TransactionResult],Field(max_length=20)]
    next_cursor: uuid.UUID | None


def event(db,approval,kind,now,transaction=None):
    db.add(AssistantEditAuditEvent(owner_user_id=approval.owner_user_id,project_id=approval.project_id,board_id=approval.board_id,
        proposal_id=approval.proposal_id,approval_id=approval.approval_id,transaction_id=transaction.transaction_id if transaction else None,
        kind=kind,payload={"payload_sha256":approval.payload_sha256,"checks_sha256":approval.checks_sha256,"inverse_sha256":approval.inverse_sha256,
            **({"request_sha256":transaction.request_sha256,"revision_id":str(transaction.committed_revision_id)} if transaction else {})},
        created_at=now,expires_at=max(approval.receipt_expires_at,now+timedelta(days=1))))


def close_approval(db,approval,reason,now):
    close_approvals(db,[approval],reason,now)


def close_approvals(db,approvals,reason,now):
    changed=[]
    for approval in approvals:
        if approval.closed_at is None:
            approval.token_digest,approval.closed_at,approval.closed_reason=None,now,reason
            changed.append(approval)
    if changed:db.flush()
    if reason!="consumed":
        for approval in changed:event(db,approval,reason,now)


def pending_locked(db,predicate,*,skip=False,limit=None):
    table=AssistantEditApproval
    query=select(table.owner_user_id,table.project_id,table.board_id,table.approval_id).where(predicate,table.closed_at.is_(None)).order_by(table.expires_at,table.approval_id)
    if limit is not None:query=query.limit(limit)
    metadata=list(db.execute(query))
    locked,eligible=set(),[]
    # Audit inserts acquire parent FK key-share locks. Acquire all parents before
    # approval rows, including in maintenance, to avoid row/parent lock cycles.
    parents=[(User,User.user_id),(Project,Project.project_id),(PcbBoard,PcbBoard.board_id)]
    # Across several historical scopes, lock every project before any board.
    # This preserves the same order even after a board changes project/owner.
    for position,(model,column) in enumerate(parents):
        for value in sorted({item[position] for item in metadata}):
            if db.scalar(select(column).where(column==value).with_for_update(skip_locked=skip)) is not None:
                locked.add((model.__tablename__,value))
    for item in metadata:
        if all((model.__tablename__,item[position]) in locked for position,(model,column) in enumerate(parents)):
            eligible.append(item[3])
    if not eligible:return []
    return list(db.scalars(select(table).where(table.approval_id.in_(eligible),predicate,table.closed_at.is_(None))
        .order_by(table.approval_id).with_for_update(skip_locked=skip).execution_options(populate_existing=True)))


def revoke_owner_approvals(db,owner,now):
    """Caller holds the owner lock and owns the complete logout transaction."""
    rows=pending_locked(db,AssistantEditApproval.owner_user_id==owner)
    close_approvals(db,rows,"logout",now)
    return len(rows)


def revoke_proposal_approvals(db,proposal,now,*,reason="dismissed"):
    rows=list(db.scalars(select(AssistantEditApproval).where(AssistantEditApproval.proposal_id==proposal.proposal_id,
        AssistantEditApproval.owner_user_id==proposal.owner_user_id,AssistantEditApproval.closed_at.is_(None)).with_for_update()))
    close_approvals(db,rows,reason,now)


def expire_approvals(db,limit=200):
    if type(limit) is not int or not 1<=limit<=10000:raise ValueError("Invalid approval cleanup batch")
    now=db.scalar(select(func.clock_timestamp()))
    table=AssistantEditApproval
    rows=pending_locked(db,table.expires_at<=now,skip=True,limit=limit)
    close_approvals(db,rows,"expired",now)
    retained=select(AssistantEditTransaction.transaction_id).where(AssistantEditTransaction.approval_id==table.approval_id).exists()
    expired=list(db.scalars(select(table.approval_id).where(table.closed_at.is_not(None),table.receipt_expires_at<=now,~retained)
        .order_by(table.receipt_expires_at,table.approval_id).limit(limit).with_for_update(skip_locked=True)))
    if expired:db.execute(delete(table).where(table.approval_id.in_(expired)))
    audit=AssistantEditAuditEvent
    audit_ids=list(db.scalars(select(audit.event_id).where(audit.expires_at<=now).order_by(audit.expires_at,audit.event_id).limit(limit).with_for_update(skip_locked=True)))
    if audit_ids:db.execute(delete(audit).where(audit.event_id.in_(audit_ids)))
    db.commit()
    return {"closed":len(rows),"receipts":len(expired),"events":len(audit_ids)}


class ApprovalStore:
    def __init__(self,db,policy=None):
        self.db,self.previews,self.policy=db,ProposalStore(db),policy or ApprovalSettings.from_environment()

    def checked(self,row,board):
        from .proposal_sources import require_ready
        now=self.previews.clock()
        require_ready(self.db,row,now)
        artifact=json.loads(self.previews.artifact(row,now))
        current=self.previews.service.revision_for_board(board)
        if current is None or current.revision_id!=row.base_revision_id:
            raise HTTPException(409,{"code":"stale_revision","current_revision_id":str(current.revision_id) if current else None})
        base,baseline,_=self.previews.service.preview(board,row.base_revision_id,[])
        if row.transaction_kind=="undo":
            from .proposal_undo import checked_undo
            from server.domain.validation import evaluate_editor_board
            operations,committed=checked_undo(self,row,artifact,base)
            preview=replace(committed,revision=base.revision)
            report,_=evaluate_editor_board(preview)
        else:
            operations=validate_prepared(artifact["prepared_operations"])
            preview,report,_=self.previews.service.preview(board,row.base_revision_id,operations)
        from .proposal_analysis_contracts import validate_analysis_requests
        from .proposal_analysis_store import preview_analyses
        requests=validate_analysis_requests(artifact["intent"].get("analysis_requests",[]))
        analyses=preview_analyses(self.db,row.board_id,row.owner_user_id,row.base_revision_id,base,preview,requests)
        checks=preview_checks(baseline,report,analyses)
        if content_hash(to_payload(base))!=row.base_sha256 or content_hash(to_payload(preview))!=row.preview_sha256 or content_hash(checks)!=content_hash(artifact["checks"]):
            raise HTTPException(409,{"code":"preview_changed","message":"Create and inspect a fresh proposal before approving"})
        committed=replace(preview,revision=base.revision+1)
        inverse=make_inverse(base,committed)
        return artifact,operations,committed,inverse,checks

    def transaction_query(self,user):
        table=AssistantEditTransaction
        return select(table).join(Project,Project.project_id==table.project_id).join(PcbBoard,
            (PcbBoard.board_id==table.board_id)&(PcbBoard.project_id==table.project_id)).where(table.owner_user_id==user,Project.owner_user_id==user)

    def owned_transaction(self,identifier,user,*,audit=False):
        query=self.transaction_query(user).where(AssistantEditTransaction.transaction_id==identifier)
        if audit:query=query.options(undefer(AssistantEditTransaction.audit_json))
        row=self.db.scalar(query)
        if row is None:raise HTTPException(404,"Edit transaction not found")
        return row

    def response(self,row,*,job=None,board=None,head_revision=None):
        if job is None:job=self.db.get(AssistantEditPostCheck,row.transaction_id)
        if job is None:raise HTTPException(500,"Edit transaction has no post-check record")
        if board is None:board=self.db.get(PcbBoard,row.board_id)
        return {"schema":"edit_transaction/1","transaction_id":str(row.transaction_id),"proposal_id":str(row.proposal_id),
            "approval_id":str(row.approval_id),"client_request_id":str(row.client_request_id),"project_id":str(row.project_id),"board_id":str(row.board_id),
            "transaction_kind":row.transaction_kind,"source_transaction_id":str(row.source_transaction_id) if row.source_transaction_id else None,
            "base_revision_id":str(row.base_revision_id),"committed_revision_id":str(row.committed_revision_id),"committed_revision":row.committed_revision,
            "committed_sha256":row.committed_sha256,"payload_sha256":row.payload_sha256,"inverse_sha256":row.inverse_sha256,"audit_sha256":row.audit_sha256,
            "created_at":row.created_at.isoformat(),"is_current":board is not None and (head_revision if head_revision is not None else board.current_revision)==row.committed_revision,
            "post_checks":{"status":job.status,"attempts":job.attempts,"revision_id":str(job.revision_id),"result_sha256":job.result_sha256,"error_code":job.error_code,
                "finished_at":job.finished_at.isoformat() if job.finished_at else None}}

    def page(self,board_id,user,before=None,limit=10):
        if type(limit) is not int or not 1<=limit<=20:raise HTTPException(422,"Page size must be between 1 and 20")
        board=self.previews.board(board_id,user)
        table=AssistantEditTransaction
        query=self.transaction_query(user).where(table.board_id==board_id,table.project_id==board.project_id)
        if before is not None:
            pivot=self.owned_transaction(before,user)
            if pivot.board_id!=board_id or pivot.project_id!=board.project_id:raise HTTPException(404,"Transaction page cursor not found")
            query=query.where(tuple_(table.created_at,table.transaction_id)<tuple_(pivot.created_at,pivot.transaction_id))
        # Bind current-head flags to the same SQL snapshot as the page, even if
        # an editor commits between the preceding scope check and this SELECT.
        rows=list(self.db.execute(query.add_columns(AssistantEditPostCheck,PcbBoard.current_revision).outerjoin(AssistantEditPostCheck,
            AssistantEditPostCheck.transaction_id==table.transaction_id).order_by(table.created_at.desc(),table.transaction_id.desc()).limit(limit+1)))
        if any(job is None for _,job,_ in rows):raise HTTPException(500,"Edit transaction has no post-check record")
        return {"schema":"edit_transactions/1","board_id":str(board_id),"transactions":[self.response(row,job=job,board=board,head_revision=head) for row,job,head in rows[:limit]],
            "next_cursor":str(rows[limit-1][0].transaction_id) if len(rows)>limit else None}

    def approve(self,identifier,user,body):
        body=ApprovePreviewRequest.model_validate(body.model_dump(mode="python",warnings=False))
        request_hash=content_hash({"proposal_id":str(identifier),**body.model_dump(mode="json",exclude={"client_request_id"})})
        if self.db.scalar(select(User.user_id).where(User.user_id==user).with_for_update()) is None:
            raise HTTPException(404,"Approval account not found")
        existing=self.db.scalar(select(AssistantEditApproval).options(undefer(AssistantEditApproval.token_digest)).where(
            AssistantEditApproval.owner_user_id==user,AssistantEditApproval.client_request_id==body.client_request_id).with_for_update())
        if existing is not None:
            if existing.proposal_id!=identifier or not hmac.compare_digest(existing.request_sha256,request_hash):
                raise HTTPException(409,"Approval request ID was used for different input")
            now=self.previews.clock()
            if existing.closed_at is not None:
                raise HTTPException(409,"This approval request is no longer active; explicitly authorize a new request")
            if existing.expires_at<=now:
                close_approval(self.db,existing,"expired",now)
                self.db.commit()
                raise HTTPException(410,"Approval request expired; explicitly authorize a new request")
            token=approval_token_for(existing.approval_id)
            if not hmac.compare_digest(hashlib.sha256(token.encode("ascii")).hexdigest(),existing.token_digest or ""):
                raise HTTPException(409,"The approval request cannot be recovered with the current server key; explicitly authorize a new request")
            result=self.grant(existing,token)
            self.db.commit()
            return result
        row=self.previews.owned(identifier,user,body=True,lock=True)
        if body.expected_revision_id!=row.base_revision_id or body.payload_sha256!=row.payload_sha256:
            raise HTTPException(409,"Approval does not match the exact proposal/base")
        if self.db.scalar(select(AssistantEditTransaction.transaction_id).where(AssistantEditTransaction.proposal_id==identifier)) is not None:
            raise HTTPException(409,"Proposal was already committed")
        board=self.db.get(PcbBoard,row.board_id)
        artifact,operations,committed,inverse,checks=self.checked(row,board)
        checks_hash=content_hash(checks)
        if body.checks_sha256!=checks_hash:raise HTTPException(409,"Approval must acknowledge these exact preview checks")
        expected_analyses=[value["evidence_sha256"] for value in checks.get("bound_analyses",[])]
        if body.analysis_acknowledgements!=expected_analyses:
            raise HTTPException(409,{"code":"analysis_acknowledgement_required","message":"Review and explicitly acknowledge every requested analysis and its unverified assumption applicability before approving"})
        expected_spice=ProposalSpiceStore(self.db).acknowledgeable(identifier,user)
        if body.spice_acknowledgements!=expected_spice:
            raise HTTPException(409,{"code":"spice_acknowledgement_required","message":"Review and acknowledge every exact terminal baseline/proposed SPICE comparison before approving"})
        if self.db.scalar(select(Project.project_id).where(Project.project_id==row.project_id).with_for_update()) is None:
            raise HTTPException(404,"Approval project not found")
        now=self.previews.clock()
        if row.expires_at<=now:raise HTTPException(410,"Proposal preview expired")
        today=now.replace(hour=0,minute=0,second=0,microsecond=0)
        table=AssistantEditApproval
        counts=self.db.execute(select(func.count().filter(table.owner_user_id==user),func.count().filter(table.project_id==row.project_id))
            .where(table.created_at>=today,((table.owner_user_id==user)|(table.project_id==row.project_id)))).one()
        if counts[0]>=self.policy.user_daily or counts[1]>=self.policy.project_daily:
            raise HTTPException(429,"Daily approval limit reached",headers={"Retry-After":"60"})
        for previous in self.db.scalars(select(table).where(table.proposal_id==identifier,table.closed_at.is_(None)).with_for_update()):
            close_approval(self.db,previous,"replaced",now)
        approval_id=uuid.uuid4()
        token=approval_token_for(approval_id)
        approval=table(approval_id=approval_id,client_request_id=body.client_request_id,owner_user_id=user,project_id=row.project_id,board_id=row.board_id,proposal_id=identifier,
            base_revision_id=row.base_revision_id,payload_sha256=row.payload_sha256,checks_sha256=checks_hash,inverse_sha256=content_hash(inverse.model_dump(mode="json")),
            request_sha256=request_hash,token_digest=hashlib.sha256(token.encode("ascii")).hexdigest(),created_at=now,expires_at=min(row.expires_at,now+timedelta(minutes=self.policy.minutes)),
            analysis_acknowledgements=expected_analyses,
            spice_acknowledgements=expected_spice,
            receipt_expires_at=row.receipt_expires_at)
        self.db.add(approval);self.db.flush()
        event(self.db,approval,"approved",now)
        grant=self.grant(approval,token)
        self.db.commit()
        return grant

    @staticmethod
    def grant(approval,token):
        return {"schema":"edit_approval/1","approval_id":str(approval.approval_id),"client_request_id":str(approval.client_request_id),
            "proposal_id":str(approval.proposal_id),"board_id":str(approval.board_id),"project_id":str(approval.project_id),
            "base_revision_id":str(approval.base_revision_id),"payload_sha256":approval.payload_sha256,"checks_sha256":approval.checks_sha256,
            "inverse_sha256":approval.inverse_sha256,"analysis_acknowledgements":approval.analysis_acknowledgements,
            "spice_acknowledgements":approval.spice_acknowledgements,"expires_at":approval.expires_at.isoformat(),"approval_token":token}

    def stage_commit(self,identifier,user,body):
        body=CommitPreviewRequest.model_validate(body.model_dump(mode="python",warnings=False))
        request_hash=content_hash({"proposal_id":str(identifier),**body.model_dump(mode="json",exclude={"approval_token"})})

        def existing():
            transaction=self.db.scalar(self.transaction_query(user).where(AssistantEditTransaction.client_request_id==body.client_request_id))
            if transaction is not None and (transaction.proposal_id!=identifier or transaction.request_sha256!=request_hash):
                raise HTTPException(409,"Commit request ID was used for different input")
            return transaction

        found=existing()
        if found is not None:return found
        row=self.previews.owned(identifier,user,body=True,lock=True)
        found=existing()
        if found is not None:return found
        already=self.db.scalar(self.transaction_query(user).where(AssistantEditTransaction.proposal_id==identifier))
        if already is not None:raise HTTPException(409,{"code":"proposal_already_committed","transaction_id":str(already.transaction_id)})
        if body.expected_revision_id!=row.base_revision_id or body.payload_sha256!=row.payload_sha256:
            raise HTTPException(409,"Commit does not match the immutable proposal/base")
        approval=self.db.scalar(select(AssistantEditApproval).options(undefer(AssistantEditApproval.token_digest)).where(
            AssistantEditApproval.approval_id==body.approval_id,AssistantEditApproval.proposal_id==identifier,AssistantEditApproval.owner_user_id==user,
            AssistantEditApproval.project_id==row.project_id,AssistantEditApproval.board_id==row.board_id).with_for_update().execution_options(populate_existing=True))
        now=self.previews.clock()
        if approval is None or body.approval_token is None or approval.closed_at is not None:
            raise HTTPException(403,{"code":"approval_required"})
        if approval.expires_at<=now:raise HTTPException(410,{"code":"approval_expired"})
        digest=hashlib.sha256(body.approval_token.get_secret_value().encode("ascii")).hexdigest()
        if not hmac.compare_digest(digest,approval.token_digest or ""):
            raise HTTPException(403,{"code":"approval_required"})
        if approval.base_revision_id!=row.base_revision_id or approval.payload_sha256!=row.payload_sha256:
            raise HTTPException(409,"Approval scope does not match this proposal")
        board=self.db.get(PcbBoard,row.board_id)
        artifact,operations,committed,inverse,checks=self.checked(row,board)
        if content_hash(checks)!=approval.checks_sha256 or content_hash(inverse.model_dump(mode="json"))!=approval.inverse_sha256:
            raise HTTPException(409,"Approval checks or inverse no longer match")
        if approval.analysis_acknowledgements!=[value["evidence_sha256"] for value in checks.get("bound_analyses",[])]:
            raise HTTPException(409,"Approval does not acknowledge the exact requested analyses")
        expected_spice=ProposalSpiceStore(self.db).acknowledgeable(identifier,user)
        if approval.spice_acknowledgements!=expected_spice:
            raise HTTPException(409,"Approval does not acknowledge each exact requested SPICE comparison")
        if row.transaction_kind=="undo":
            from server.domain.inverse_transactions import InverseTransaction
            revision,run,_=self.previews.service.stage_inverse_commit(board,row.base_revision_id,body.client_request_id,
                uuid.UUID(operations[0]["operation_id"]),InverseTransaction.model_validate(operations[0]["payload"]))
        else:
            revision,run,_=self.previews.service.stage_commit(board,row.base_revision_id,body.client_request_id,operations)
        if revision.canonical_payload!=to_payload(committed):raise HTTPException(409,"Committed content differs from approved preview")
        now=self.previews.clock()
        if now>=approval.expires_at:raise HTTPException(410,{"code":"approval_expired"})
        close_approval(self.db,approval,"consumed",now)
        inverse_json=canonical_json(inverse.model_dump(mode="json"))
        spice_pairs=list(self.db.scalars(select(AssistantProposalSpicePair).where(AssistantProposalSpicePair.proposal_id==identifier,
            AssistantProposalSpicePair.owner_user_id==user).order_by(AssistantProposalSpicePair.created_at,AssistantProposalSpicePair.pair_id)))
        spice_comparisons=[pair_view(self.db,pair).preview_evidence.model_dump(mode="json",by_alias=True) for pair in spice_pairs]
        audit_json=canonical_json({"schema":"edit_transaction_audit/1","proposal_id":str(identifier),"approval_id":str(approval.approval_id),
            "source":artifact.get("source"),
            "analysis_acknowledgements":approval.analysis_acknowledgements,
            "spice_acknowledgements":approval.spice_acknowledgements,
            "proposal_spice_comparisons":spice_comparisons,
            "transaction_kind":row.transaction_kind,"source_transaction_id":str(row.source_transaction_id) if row.source_transaction_id else None,
            "payload_sha256":row.payload_sha256,"base_sha256":row.base_sha256,"preview_sha256":row.preview_sha256,"checks_sha256":approval.checks_sha256,
            "intent":artifact["intent"],"prepared_operations":operations,"changes":artifact["changes"],"preview_checks":checks,
            "post_commit_checks":"pending"})
        if len(audit_json.encode("utf-8"))>16*1024*1024:raise HTTPException(413,"Transaction audit exceeds 16 MiB")
        transaction=AssistantEditTransaction(transaction_id=uuid.uuid4(),owner_user_id=user,project_id=row.project_id,board_id=row.board_id,
            transaction_kind=row.transaction_kind,source_transaction_id=row.source_transaction_id,
            proposal_id=identifier,approval_id=approval.approval_id,client_request_id=body.client_request_id,request_sha256=request_hash,payload_sha256=row.payload_sha256,
            base_revision_id=row.base_revision_id,committed_revision_id=revision.revision_id,committed_revision=revision.revision,committed_sha256=content_hash(revision.canonical_payload),
            inverse_sha256=approval.inverse_sha256,inverse_json=inverse_json,inverse_bytes=len(inverse_json.encode("utf-8")),
            audit_sha256=hashlib.sha256(audit_json.encode("utf-8")).hexdigest(),audit_json=audit_json,audit_bytes=len(audit_json.encode("utf-8")),created_at=now)
        self.db.add(transaction);self.db.flush()
        self.db.add(AssistantEditPostCheck(transaction_id=transaction.transaction_id,revision_id=revision.revision_id,status="pending",attempts=0,next_run_at=now,created_at=now))
        for pair in spice_pairs:ProposalSpiceStore(self.db).enqueue_post_commit(pair,transaction)
        event(self.db,approval,"committed",now,transaction)
        self.db.flush()
        return transaction

    def commit(self,identifier,user,body):
        try:
            transaction=self.stage_commit(identifier,user,body)
            self.db.commit()
        except IntegrityError as error:
            self.db.rollback()
            constraint=getattr(getattr(error.orig,"diag",None),"constraint_name",None)
            if constraint=="ck_edit_approval_commit_expiry":raise HTTPException(410,{"code":"approval_expired"}) from None
            if constraint in {"uq_edit_transaction_request","uq_edit_transaction_proposal","uq_edit_transaction_approval","uq_edit_transaction_revision"}:
                raise HTTPException(409,"Proposal transaction conflicts with an existing publication") from None
            raise
        except Exception:
            self.db.rollback()
            raise
        return self.response(transaction)

    def audit(self,identifier,user):
        row=self.owned_transaction(identifier,user,audit=True)
        raw=row.audit_json.encode("utf-8")
        if len(raw)!=row.audit_bytes or hashlib.sha256(raw).hexdigest()!=row.audit_sha256:
            raise HTTPException(500,"Transaction audit failed integrity checks")
        return row,row.audit_json

    def revoke(self,identifier,user,payload_sha256):
        row=self.previews.owned(identifier,user,lock=True)
        if row.payload_sha256!=payload_sha256:raise HTTPException(409,"Revocation receipt does not match the proposal")
        now=self.previews.clock()
        approvals=list(self.db.scalars(select(AssistantEditApproval).where(AssistantEditApproval.proposal_id==identifier,
            AssistantEditApproval.owner_user_id==user,AssistantEditApproval.closed_at.is_(None)).with_for_update()))
        close_approvals(self.db,approvals,"revoked",now)
        self.db.commit()
        return {"revoked":len(approvals)}
