"""Immutable model origins and effective source authority; no provider calls."""
from typing import Annotated
import uuid

from fastapi import HTTPException
from pydantic import Field, field_validator
from sqlalchemy import String, and_, cast, func, or_, select

from server.models import AssistantEditProposal, AssistantMessage, AssistantSession, AssistantToolRun
from .dcp import DcpModel
from .spec_models import Sha256


class ModelDraftSource(DcpModel):
    session_id: uuid.UUID
    message_id: uuid.UUID
    call_id: Annotated[str,Field(strict=True,min_length=1,max_length=255,pattern=r"^[^\x00-\x1f\x7f]+$")]
    arguments_sha256: Sha256
    request_sha256: Sha256
    model: Annotated[str,Field(strict=True,min_length=1,max_length=255)]
    provider_binding: Sha256
    consent_generation: Annotated[int,Field(strict=True,ge=1)]

    @field_validator("call_id")
    @classmethod
    def nonblank(cls,value):
        if not value.strip():raise ValueError("Tool call identity must not be blank")
        return value


SOURCE_COLUMNS={name:"source_"+name for name in ModelDraftSource.model_fields}


def source_from_row(row):
    values={name:getattr(row,column,None) for name,column in SOURCE_COLUMNS.items()}
    if all(value is None for value in values.values()):return None
    try:return ModelDraftSource.model_validate(values)
    except ValueError:raise HTTPException(500,"Saved model source failed integrity checks") from None


def source_states(db,identifiers,now):
    """One bounded metadata query; never load prompts, responses or trace bodies."""
    if not identifiers:return {}
    p,m,s,t=AssistantEditProposal,AssistantMessage,AssistantSession,AssistantToolRun
    snapshot=and_(s.owner_user_id==p.owner_user_id,s.board_id==p.board_id,m.session_id==p.source_session_id,
        m.board_revision_id==p.base_revision_id,m.request_hash==p.source_request_sha256,m.model==p.source_model,
        s.provider_consent.is_(True),s.provider_binding==p.source_provider_binding,s.consent_generation==p.source_consent_generation,
        s.deleted_at.is_(None),or_(s.expires_at.is_(None),s.expires_at>now),m.cancel_requested.is_(False))
    trace=and_(t.tool=="propose_edit",t.arguments_digest==p.source_arguments_sha256,
        t.result["call_id"].astext==p.source_call_id,t.result["tool"].astext=="propose_edit",t.result["status"].astext=="ok",
        t.result["board_id"].astext==cast(p.board_id,String),t.result["rev"].astext==cast(p.base_revision,String),
        t.result["data"]["proposal"]["proposal_id"].astext==cast(p.proposal_id,String),
        t.result["data"]["proposal"]["payload_sha256"].astext==p.payload_sha256)
    cited=m.response["evidence_ids"].op("@>")(func.jsonb_build_array(p.source_call_id))
    referred=or_(m.response["proposal_id"].astext==cast(p.proposal_id,String),
        m.response["actions"].op("@>")(func.jsonb_build_array(func.jsonb_build_object("type","show_proposal","proposal_id",cast(p.proposal_id,String)))))
    rows=db.execute(select(p.proposal_id,m.status,m.lease_expires_at,snapshot.label("snapshot_ok"),trace.label("trace_ok"),and_(cited,referred).label("cited")).select_from(p)
        .outerjoin(m,m.message_id==p.source_message_id).outerjoin(s,s.session_id==p.source_session_id)
        .outerjoin(t,and_(t.message_id==p.source_message_id,t.call_id==p.source_call_id))
        .where(p.proposal_id.in_(identifiers),p.source_message_id.is_not(None)))
    result={}
    for row in rows:
        state="source_unavailable"
        if row.snapshot_ok and row.trace_ok:
            if row.status=="running" and row.lease_expires_at is not None and row.lease_expires_at>now:state="pending_source"
            elif row.status=="completed" and row.cited:state="draft"
        result[row.proposal_id]=state
    return result


def require_ready(db,row,now):
    if source_from_row(row) is None:return
    state=source_states(db,[row.proposal_id],now).get(row.proposal_id,"source_unavailable")
    if state!="draft":raise HTTPException(409 if state=="pending_source" else 410,{"code":state})


def lock_source(db,row):
    source=source_from_row(row)
    if source is None:return None
    from .turn_locks import lock_turn
    return lock_turn(db,source.message_id,owner_user_id=row.owner_user_id,board_id=row.board_id,session_id=source.session_id)
