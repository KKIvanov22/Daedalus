"""Owned undo proposals reuse the complete preview/approval/publication lifecycle."""
from dataclasses import replace
import hashlib
from typing import Annotated
import uuid

from fastapi import HTTPException
from pydantic import Field, field_validator, model_validator
from sqlalchemy.orm import undefer

from server.domain.board_changes import content_hash, exact_changes
from server.domain.inverse_transactions import InverseTransaction, apply_inverse
from server.domain.serialization import to_payload
from server.domain.validation import evaluate_editor_board
from server.models import AssistantEditTransaction
from .dcp import DcpModel
from .proposal_artifacts import preview_checks, seal_preview, validate_undo_operation
from .proposal_operations import Note, MAX_INTENT_BYTES
from .spec_models import Sha256
from .proposal_analysis_contracts import AnalysisRequests, validate_analysis_requests


class UndoProposalRequest(DcpModel):
    client_request_id: uuid.UUID
    expected_revision_id: uuid.UUID
    inverse_sha256: Sha256
    rationale: Note
    expected_benefit: Note
    risks: Annotated[list[Note],Field(max_length=16)]
    analysis_requests: AnalysisRequests = Field(default_factory=list)

    _analysis_requests=field_validator("analysis_requests")(validate_analysis_requests)

    @model_validator(mode="after")
    def byte_budget(self):
        if len(self.model_dump_json(exclude_unset=True).encode("utf-8"))>MAX_INTENT_BYTES:
            raise ValueError("Undo intent exceeds 128 KiB")
        return self


def source_journal(store,identifier,user):
    query=store.transaction_query(user).where(AssistantEditTransaction.transaction_id==identifier).options(undefer(AssistantEditTransaction.inverse_json))
    source=store.db.scalar(query.execution_options(populate_existing=True))
    if source is None:raise HTTPException(404,"Edit transaction not found")
    raw=source.inverse_json.encode("utf-8")
    if len(raw)!=source.inverse_bytes or hashlib.sha256(raw).hexdigest()!=source.inverse_sha256:
        raise HTTPException(500,"Stored inverse failed integrity checks")
    try:journal=InverseTransaction.model_validate_json(raw)
    except ValueError:raise HTTPException(500,"Stored inverse failed its contract") from None
    if journal.board_id!=source.board_id or journal.expected_revision!=source.committed_revision:
        raise HTTPException(500,"Stored inverse failed revision binding")
    return source,journal


def checked_undo(store,row,artifact,base):
    source,journal=source_journal(store,row.source_transaction_id,row.owner_user_id)
    if source.board_id!=row.board_id or source.project_id!=row.project_id or source.committed_revision_id!=row.base_revision_id:
        raise HTTPException(409,"Undo source differs from its exact saved base")
    operations=validate_undo_operation(artifact["prepared_operations"])
    if operations[0]["payload"]!=journal.model_dump(mode="json") or artifact.get("source_inverse_sha256")!=source.inverse_sha256:
        raise HTTPException(500,"Undo preview differs from the protected stored inverse")
    committed=apply_inverse(base,journal)
    return operations,committed


def create_undo(store,identifier,user,request):
    request=UndoProposalRequest.model_validate(request.model_dump(mode="python",exclude_unset=True,warnings=False))
    source=store.owned_transaction(identifier,user)
    previews=store.previews
    board=previews.board(source.board_id,user,lock=True)
    # Re-read scope after the same owner/project/board locks used by admission.
    source,journal=source_journal(store,identifier,user)
    digest=content_hash({"kind":"undo","source_transaction_id":str(identifier),"project_id":str(board.project_id),
        "board_id":str(board.board_id),"request":request.model_dump(mode="json",exclude_unset=True)})

    def build(proposal_id):
        if source.project_id!=board.project_id or request.expected_revision_id!=source.committed_revision_id or request.inverse_sha256!=source.inverse_sha256:
            raise HTTPException(409,"Undo must bind the exact source revision and inverse")
        base,baseline,_=previews.service.preview(board,request.expected_revision_id,[])
        restored=apply_inverse(base,journal)
        preview=replace(restored,revision=base.revision)
        report,_=evaluate_editor_board(preview)
        before,after=to_payload(base),to_payload(preview)
        from .proposal_analysis_store import preview_analyses
        analyses=preview_analyses(store.db,board.board_id,user,request.expected_revision_id,base,preview,request.analysis_requests)
        checks=preview_checks(baseline,report,analyses)
        operations=[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"apply_inverse","payload":journal.model_dump(mode="json")}]
        payload={"schema":"edit_proposal/1","transaction_kind":"undo","source_transaction_id":str(identifier),"source_inverse_sha256":source.inverse_sha256,
            "proposal_id":str(proposal_id),"owner_user_id":str(user),"project_id":str(board.project_id),"board_id":str(board.board_id),
            "base_revision_id":str(request.expected_revision_id),"base_revision":base.revision,"request_sha256":digest,
            "base_sha256":content_hash(before),"preview_sha256":content_hash(after),
            "intent":request.model_dump(mode="json",exclude_unset=True,include={"rationale","expected_benefit","risks","analysis_requests"}),"prepared_operations":operations,
            "preview":after,"changes":exact_changes(before,after),"checks":checks,"checks_sha256":content_hash(checks)}
        return seal_preview(payload,1)

    return previews.admit(board,user,request,digest,build,kind="undo",source_transaction_id=identifier)
