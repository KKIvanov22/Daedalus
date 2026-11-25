"""Server-scoped model draft admission; draft, trace and event are one write."""
import json
from copy import deepcopy
import time
import uuid

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from server.models import AssistantEditProposal, AssistantToolRun
from .dcp import DcpModel, ToolResult, packet
from .proposal_artifacts import build_preview, request_hash, seal_preview
from .proposal_operations import CreateProposalRequest
from .proposal_sources import ModelDraftSource, source_from_row
from .proposal_store import ProposalStore
from .proposal_wire import proposal_wire_contract
from .retention_policy import unavailable
from .sessions import SessionStore, digest
from .spec_models import Sha256
from .turn_locks import lock_turn


class ModelDraftScope(DcpModel):
    """Internal admitted-worker context. Never part of tool arguments."""
    user_id: uuid.UUID
    board_id: uuid.UUID
    revision_id: uuid.UUID
    revision: int = Field(strict=True,ge=1)
    message_id: uuid.UUID
    request_sha256: Sha256
    model: str = Field(strict=True,min_length=1,max_length=255)
    provider_binding: Sha256


class ModelDraftStore:
    def __init__(self,db,scope):
        self.db=db
        self.scope=ModelDraftScope.model_validate(scope.model_dump(mode="python",warnings=False))
        self.previews=ProposalStore(db)

    def stage(self,call,operations):
        started=time.monotonic()
        if call.name!="propose_edit":raise HTTPException(422,"Unsupported model draft tool")
        arguments=deepcopy(call.arguments)
        intent=proposal_wire_contract(operations).decode(arguments)
        context=self.scope
        board=self.previews.board(context.board_id,context.user_id,lock=True)
        scope=lock_turn(self.db,context.message_id,owner_user_id=context.user_id,board_id=context.board_id)
        now=self.previews.clock()
        if scope is None:raise HTTPException(410,{"code":"source_turn_unavailable"})
        message,session=scope.message,scope.session
        if message.status!="running" or message.cancel_requested or unavailable(session,now) or not session.provider_consent or message.lease_expires_at is None or message.lease_expires_at<=now:
            raise HTTPException(409,{"code":"source_turn_unavailable"})
        current=self.previews.service.revision_for_board(board)
        if current is None or current.revision_id!=context.revision_id or current.revision!=context.revision or message.board_revision_id!=context.revision_id:
            raise HTTPException(409,{"code":"stale_revision"})
        if message.request_hash!=context.request_sha256 or digest(message.request)!=context.request_sha256 or message.model!=context.model or session.provider_binding!=context.provider_binding:
            raise HTTPException(409,{"code":"source_scope_changed"})
        source=ModelDraftSource(session_id=session.session_id,message_id=message.message_id,call_id=call.id,arguments_sha256=digest(arguments),
            request_sha256=message.request_hash,model=message.model,provider_binding=session.provider_binding,consent_generation=session.consent_generation)
        request_id=uuid.uuid5(context.message_id,"proposal:"+call.id)
        prior=self.db.scalar(select(AssistantToolRun).where(AssistantToolRun.message_id==context.message_id,AssistantToolRun.call_id==call.id))
        if prior is not None:
            try:result=ToolResult.model_validate(prior.result)
            except ValueError:raise HTTPException(409,"Saved model tool trace failed integrity checks") from None
            receipt=result.data.get("proposal")
            if not isinstance(receipt,dict) or prior.tool!=call.name or prior.arguments_digest!=source.arguments_sha256 or result.call_id!=call.id or result.tool!=call.name or result.status!="ok" or result.board_id!=str(context.board_id) or result.rev!=context.revision or receipt.get("source")!=source.model_dump(mode="json"):
                raise HTTPException(409,"Model tool call ID was used for different input")
            try:identifier=uuid.UUID(receipt["proposal_id"])
            except (KeyError,TypeError,ValueError):raise HTTPException(409,"Saved model tool trace has no exact proposal") from None
            saved=self.db.scalar(select(AssistantEditProposal).where(AssistantEditProposal.proposal_id==identifier,AssistantEditProposal.owner_user_id==context.user_id,
                AssistantEditProposal.board_id==context.board_id,AssistantEditProposal.project_id==board.project_id,AssistantEditProposal.base_revision_id==context.revision_id,
                AssistantEditProposal.client_request_id==request_id))
            if saved is None or source_from_row(saved)!=source or saved.payload_sha256!=receipt.get("payload_sha256"):
                raise HTTPException(409,"Saved model tool trace does not match its immutable proposal")
            return result
        request=CreateProposalRequest.model_validate({**intent.model_dump(mode="python",exclude_unset=True),
            "client_request_id":request_id,"expected_revision_id":context.revision_id})
        if self.db.scalar(select(AssistantEditProposal.proposal_id).where(AssistantEditProposal.owner_user_id==context.user_id,AssistantEditProposal.client_request_id==request.client_request_id)) is not None:
            raise HTTPException(409,"Model draft request has no matching atomic tool trace")
        def build(identifier):
            artifact=build_preview(self.previews.service,board,context.user_id,identifier,request)
            value=json.loads(artifact.payload_json);value["source"]=source.model_dump(mode="json")
            return seal_preview(value,artifact.operation_count)
        receipt=self.previews.admit(board,context.user_id,request,request_hash(request,project_id=board.project_id,board_id=board.board_id),build,source=source,commit=False)
        result=ToolResult(call_id=call.id,tool=call.name,board_id=str(board.board_id),rev=context.revision,status="ok",data={"proposal":receipt},
            evidence=[f"board:{board.board_id}:{context.revision}",f"proposal:{receipt['proposal_id']}:{receipt['payload_sha256']}"],
            warnings=["Unapproved draft. A successful source turn and explicit owner approval are required before any edit can be committed."])
        value=packet(result)
        self.db.add(AssistantToolRun(message_id=context.message_id,call_id=call.id,tool=call.name,arguments_digest=source.arguments_sha256,result=value,duration_ms=int((time.monotonic()-started)*1000)))
        SessionStore(self.db).publish(session,"tool_completed",{"call_id":call.id,"tool":call.name,"status":result.status},context.message_id)
        self.db.flush()
        return result

    def create(self,call,operations):
        try:
            result=self.stage(call,operations)
            self.db.commit()
            return result
        except IntegrityError as error:
            self.db.rollback()
            constraint=getattr(getattr(error.orig,"diag",None),"constraint_name",None)
            if constraint in {"ck_model_draft_source","ck_model_source_commit"}:
                raise HTTPException(409,{"code":"source_turn_unavailable"}) from None
            raise
        except Exception:
            self.db.rollback()
            raise
