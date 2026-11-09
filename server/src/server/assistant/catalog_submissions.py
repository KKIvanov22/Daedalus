"""Durable exact user intents; no replay without an explicit execute request."""
from datetime import datetime, timedelta, timezone
import hashlib
from typing import Annotated, Literal, Union
import uuid

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, TypeAdapter
from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.orm import undefer

from server.models import CatalogSubmission, ComponentSpecRevision, ComponentCatalogPart, Project
from .catalog_store import CatalogStore
from .dcp import DcpModel
from .document_store import digest
from .spec_models import CreateSpecReview, WithdrawSpecReview, PartIdentity, Sha256


class ReviewSubmission(DcpModel):
    kind: Literal["review"]
    body: CreateSpecReview


class WithdrawalSubmission(DcpModel):
    kind: Literal["withdrawal"]
    part_id: uuid.UUID
    body: WithdrawSpecReview


SubmissionInput = Annotated[Union[ReviewSubmission,WithdrawalSubmission],Field(discriminator="kind")]
INPUT = TypeAdapter(SubmissionInput)


class SubmissionReceipt(DcpModel):
    payload_sha256: Annotated[str,Field(pattern=r"^[a-f0-9]{64}$")]


class SubmissionSettings(DcpModel):
    user_records: Annotated[int,Field(strict=True,ge=1,le=1000)] = 64
    project_records: Annotated[int,Field(strict=True,ge=1,le=1000)] = 32
    retention_hours: Annotated[int,Field(strict=True,ge=1,le=168)] = 24

    @classmethod
    def from_environment(cls):
        import os
        prefix="ASSISTANT_CATALOG_RECOVERY_"
        return cls(**{key:int(os.environ[prefix+key.upper()]) for key in cls.model_fields if prefix+key.upper() in os.environ})


class CommandPart(DcpModel):
    part_id: uuid.UUID
    project_id: uuid.UUID
    identity: PartIdentity
    identity_sha256: Sha256
    head_revision_id: uuid.UUID
    head_sha256: Sha256
    state: Literal["reviewed","withdrawn"]
    version: Annotated[int,Field(ge=1)]
    review_count: Annotated[int,Field(ge=1)]
    stored_bytes: Annotated[int,Field(ge=1)]
    withdrawal_reserved_bytes: Annotated[int,Field(ge=0)]
    created_at: AwareDatetime
    updated_at: AwareDatetime


class CommandRevision(DcpModel):
    revision_id: uuid.UUID
    part_id: uuid.UUID
    project_id: uuid.UUID
    reviewed_by_user_id: uuid.UUID
    version: Annotated[int,Field(ge=1)]
    previous_revision_id: uuid.UUID | None
    previous_sha256: Sha256 | None
    state: Literal["reviewed","withdrawn"]
    record_sha256: Sha256
    record_bytes: Annotated[int,Field(ge=1,le=294912)]
    created_at: AwareDatetime


class CommandResult(DcpModel):
    part: CommandPart
    revision: CommandRevision
    is_current: bool


class SubmissionSummary(DcpModel):
    schema_: Literal["catalog_submission/1"] = Field(alias="schema",default="catalog_submission/1")
    board_id: uuid.UUID
    project_id: uuid.UUID
    client_request_id: uuid.UUID
    payload_sha256: Sha256
    created_at: AwareDatetime
    expires_at: AwareDatetime
    kind: Literal["review","withdrawal"]
    status: Literal["recorded","unconfirmed"]
    identity: PartIdentity | None
    part_id: uuid.UUID | None
    result: CommandResult | None


class SubmissionDetail(SubmissionSummary):
    input_json: Annotated[str,Field(max_length=131072,json_schema_extra={"contentMediaType":"application/json","contentSchema":{"$ref":"https://daedalus.local/schemas/catalog_submission_input/1"}})]


class SubmissionPage(DcpModel):
    schema_: Literal["catalog_submissions/1"] = Field(alias="schema",default="catalog_submissions/1")
    project_id: uuid.UUID
    submissions: Annotated[list[SubmissionSummary],Field(max_length=5)]
    next_cursor: uuid.UUID | None
    retention_hours: Annotated[int,Field(ge=1,le=168)]
    has_unconfirmed: bool


class SubmissionDismissed(DcpModel):
    removed: Literal[True]
    recorded_result: CommandResult | None


def expire_submissions(db,limit=200):
    # Row locks serialize against execution/dismissal; skip active commands.
    ids=select(CatalogSubmission.owner_user_id,CatalogSubmission.client_request_id).where(CatalogSubmission.expires_at<=func.clock_timestamp()).order_by(CatalogSubmission.expires_at).limit(limit).with_for_update(skip_locked=True)
    keys=list(db.execute(ids))
    if keys:db.execute(delete(CatalogSubmission).where(tuple_(CatalogSubmission.owner_user_id,CatalogSubmission.client_request_id).in_(keys)))
    db.commit()
    return len(keys)


class SubmissionStore:
    def __init__(self,db,policy=None):
        self.db,self.catalog,self.policy=db,CatalogStore(db),policy or SubmissionSettings.from_environment()

    def scope(self,board,user,lock=False):
        project=self.catalog.documents.board_project(board,user)
        if not lock:return project.project_id
        self.catalog._parents(project.project_id,user)
        # Recheck after waiting on the same user/project locks as publication.
        return self.catalog.documents.board_project(board,user).project_id

    def owned(self,board,user,identifier,lock=False):
        project=self.scope(board,user,lock)
        query=select(CatalogSubmission).options(undefer(CatalogSubmission.payload_json)).where(CatalogSubmission.owner_user_id==user,CatalogSubmission.client_request_id==identifier,CatalogSubmission.project_id==project,CatalogSubmission.board_id==board,CatalogSubmission.expires_at>func.clock_timestamp())
        if lock:query=query.with_for_update()
        row=self.db.scalar(query.execution_options(populate_existing=True))
        if row is None:raise HTTPException(404,"Catalog submission recovery record not found or expired")
        return row

    def input(self,row):
        try:
            raw=row.payload_json.encode()
            if len(raw)!=row.payload_bytes or hashlib.sha256(raw).hexdigest()!=row.payload_sha256:raise ValueError()
            value=INPUT.validate_json(raw)
            if value.body.client_request_id!=row.client_request_id:raise ValueError()
            return value
        except ValueError:raise HTTPException(500,"Saved catalog submission failed integrity checks") from None

    def result(self,row,value,revisions=None,parts=None):
        # Match the original publication hash, including operation/project/part.
        content={"operation":"catalog_review" if value.kind=="review" else "catalog_withdraw","project_id":str(row.project_id),**value.body.model_dump(mode="json")}
        if value.kind=="withdrawal":content["part_id"]=str(value.part_id)
        revision=revisions.get(row.client_request_id) if revisions is not None else self.db.scalar(select(ComponentSpecRevision).where(ComponentSpecRevision.owner_user_id==row.owner_user_id,ComponentSpecRevision.client_request_id==row.client_request_id))
        if revision is None:return None
        if revision.project_id!=row.project_id or revision.request_hash!=digest(content):raise HTTPException(409,"Request ID was used for different catalog input")
        part=parts.get(revision.part_id) if parts is not None else self.catalog.owned(revision.part_id,row.owner_user_id)
        if part is None or part.project_id!=row.project_id:raise HTTPException(500,"Saved submission result failed project binding")
        return self.catalog.response(part,revision)

    def payload(self,row,detail=False,revisions=None,parts=None):
        value=self.input(row);result=self.result(row,value,revisions,parts)
        return {"schema":"catalog_submission/1","board_id":str(row.board_id),"project_id":str(row.project_id),"client_request_id":str(row.client_request_id),"payload_sha256":row.payload_sha256,"created_at":row.created_at.isoformat(),"expires_at":row.expires_at.isoformat(),"kind":value.kind,"status":"recorded" if result else "unconfirmed","identity":value.body.content.identity.model_dump() if value.kind=="review" else None,"part_id":str(value.part_id) if value.kind=="withdrawal" else result["part"]["part_id"] if result else None,"result":result,**({"input_json":row.payload_json} if detail else {})}

    def prepare(self,board,user,value):
        project=self.scope(board,user,True)
        if value.kind=="withdrawal" and self.catalog.owned(value.part_id,user).project_id!=project:raise HTTPException(404,"Catalog part not found")
        raw=value.model_dump_json().encode()
        if len(raw)>131072:raise HTTPException(413,"Complete catalog submission exceeds 128 KiB")
        sha=hashlib.sha256(raw).hexdigest()
        row=self.db.get(CatalogSubmission,(user,value.body.client_request_id))
        if row:
            if row.board_id!=board or row.project_id!=project or row.payload_sha256!=sha:raise HTTPException(409,"Recovery request ID was used for different input")
            if row.expires_at<=datetime.now(timezone.utc):raise HTTPException(410,"Recovery request expired; inspect catalog history before creating a new request")
            return self.payload(row,True)
        self.db.execute(delete(CatalogSubmission).where(CatalogSubmission.owner_user_id==user,CatalogSubmission.expires_at<=func.clock_timestamp()))
        for predicate,cap in [(CatalogSubmission.owner_user_id==user,self.policy.user_records),(CatalogSubmission.project_id==project,self.policy.project_records)]:
            if self.db.scalar(select(func.count()).select_from(CatalogSubmission).where(predicate))>=cap:raise HTTPException(429,"Resolve or dismiss earlier catalog submissions before adding another",headers={"Retry-After":"60"})
        now=datetime.now(timezone.utc)
        row=CatalogSubmission(owner_user_id=user,client_request_id=value.body.client_request_id,board_id=board,project_id=project,payload_json=raw.decode(),payload_bytes=len(raw),payload_sha256=sha,created_at=now,expires_at=now+timedelta(hours=self.policy.retention_hours))
        self.db.add(row);self.db.flush()
        response=self.payload(row,True)
        self.db.commit()
        return response

    def execute(self,board,user,identifier,receipt):
        row=self.owned(board,user,identifier,True)
        if row.payload_sha256!=receipt.payload_sha256:raise HTTPException(409,"Recovery receipt does not match this exact submission")
        value=self.input(row)
        saved=self.result(row,value)
        if saved is not None:return saved
        # CatalogStore commits the append-only result; recovery status is derived
        # from that same idempotent request, never a separately committed flag.
        try:
            return self.catalog.review(board,user,value.body) if value.kind=="review" else self.catalog.withdraw(value.part_id,user,value.body)
        except HTTPException as error:
            if error.status_code not in {404,409,413,422}:raise
            # These are definitive command rejections. Roll back any admission
            # work before removing its recovery body, then serialize again in
            # case a simultaneous identical execution completed meanwhile.
            self.db.rollback()
            row=self.owned(board,user,identifier,True)
            saved=self.result(row,self.input(row))
            if saved is not None:return saved
            self.db.delete(row);self.db.commit()
            raise error

    def dismiss(self,board,user,identifier,receipt):
        row=self.owned(board,user,identifier,True)
        if row.payload_sha256!=receipt.payload_sha256:raise HTTPException(409,"Recovery receipt does not match this exact submission")
        value=self.payload(row)
        self.db.delete(row);self.db.commit()
        return {"removed":True,"recorded_result":value["result"]}

    def page(self,board,user,before=None):
        project=self.scope(board,user)
        query=select(CatalogSubmission).where(CatalogSubmission.owner_user_id==user,CatalogSubmission.project_id==project,CatalogSubmission.board_id==board,CatalogSubmission.expires_at>func.clock_timestamp())
        recorded=select(ComponentSpecRevision.revision_id).where(ComponentSpecRevision.owner_user_id==CatalogSubmission.owner_user_id,ComponentSpecRevision.client_request_id==CatalogSubmission.client_request_id).exists()
        has_unconfirmed=self.db.scalar(select(query.where(~recorded).exists()))
        if before:
            pivot=self.owned(board,user,before)
            query=query.where(tuple_(CatalogSubmission.created_at,CatalogSubmission.client_request_id)<tuple_(pivot.created_at,pivot.client_request_id))
        rows=list(self.db.scalars(query.options(undefer(CatalogSubmission.payload_json)).order_by(CatalogSubmission.created_at.desc(),CatalogSubmission.client_request_id.desc()).limit(6)))
        ids=[row.client_request_id for row in rows[:5]]
        revisions={row.client_request_id:row for row in self.db.scalars(select(ComponentSpecRevision).where(ComponentSpecRevision.owner_user_id==user,ComponentSpecRevision.client_request_id.in_(ids)))} if ids else {}
        part_ids={row.part_id for row in revisions.values()}
        parts={part.part_id:part for part in self.db.scalars(select(ComponentCatalogPart).join(Project,Project.project_id==ComponentCatalogPart.project_id).where(ComponentCatalogPart.part_id.in_(part_ids),ComponentCatalogPart.project_id==project,ComponentCatalogPart.owner_user_id==user,Project.owner_user_id==user))} if part_ids else {}
        return {"schema":"catalog_submissions/1","project_id":str(project),"submissions":[self.payload(row,revisions=revisions,parts=parts) for row in rows[:5]],"next_cursor":str(rows[4].client_request_id) if len(rows)>5 else None,"retention_hours":self.policy.retention_hours,"has_unconfirmed":has_unconfirmed}
