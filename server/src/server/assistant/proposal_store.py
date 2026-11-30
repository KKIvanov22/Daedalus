"""Owned immutable preview admission and bounded, non-executable receipts."""
from datetime import timedelta, timezone
import hashlib
import json
import uuid
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import delete, func, or_, select, tuple_, update
from sqlalchemy.orm import undefer

from server.models import AssistantEditProposal, AssistantEditTransaction, PcbBoard, PcbBoardRevision, Project, User
from server.domain.serialization import from_payload, to_payload
from .dcp import DcpModel
from .proposal_artifacts import build_preview, content_hash, request_hash, validate_prepared, validate_undo_operation, canonical_json
from .proposal_operations import CreateProposalRequest
from .spec_models import Sha256
from .proposal_lineage import TransactionLineage
from .proposal_sources import ModelDraftSource, SOURCE_COLUMNS, source_from_row, source_states, lock_source


class ProposalReceipt(TransactionLineage):
    schema_: Literal["edit_proposal_receipt/1"] = Field(alias="schema", default="edit_proposal_receipt/1")
    proposal_id: uuid.UUID
    client_request_id: uuid.UUID
    board_id: uuid.UUID
    project_id: uuid.UUID
    base_revision_id: uuid.UUID
    base_revision: Annotated[int, Field(strict=True, ge=1)]
    request_sha256: Sha256
    base_sha256: Sha256
    preview_sha256: Sha256
    payload_sha256: Sha256
    payload_bytes: Annotated[int, Field(strict=True, ge=1, le=16777216)]
    operation_count: Annotated[int, Field(strict=True, ge=1, le=1000)]
    change_count: Annotated[int, Field(strict=True, ge=1)]
    status: Literal["draft", "pending_source", "source_unavailable", "expired", "dismissed", "logout", "committed"]
    source: ModelDraftSource | None = None
    transaction_id: uuid.UUID | None
    created_at: AwareDatetime
    expires_at: AwareDatetime
    receipt_expires_at: AwareDatetime


class ProposalPage(DcpModel):
    schema_: Literal["edit_proposals/1"] = Field(alias="schema", default="edit_proposals/1")
    board_id: uuid.UUID
    proposals: Annotated[list[ProposalReceipt], Field(max_length=20)]
    next_cursor: uuid.UUID | None


class DismissPreviewRequest(DcpModel):
    payload_sha256: Sha256


class ProposalSettings(DcpModel):
    user_records: Annotated[int, Field(strict=True, ge=1, le=1000)] = 64
    project_records: Annotated[int, Field(strict=True, ge=1, le=1000)] = 32
    user_bytes: Annotated[int, Field(strict=True, ge=16777216, le=1073741824)] = 134217728
    project_bytes: Annotated[int, Field(strict=True, ge=16777216, le=1073741824)] = 67108864
    user_daily: Annotated[int, Field(strict=True, ge=1, le=10000)] = 128
    project_daily: Annotated[int, Field(strict=True, ge=1, le=10000)] = 64
    max_spice_pairs_per_draft: Annotated[int, Field(strict=True, ge=1, le=8)] = 4
    retention_hours: Annotated[int, Field(strict=True, ge=1, le=168)] = 24
    receipt_days: Annotated[int, Field(strict=True, ge=1, le=365)] = 30
    read_rate_limit: Annotated[int, Field(strict=True, ge=1, le=600)] = 120
    write_rate_limit: Annotated[int, Field(strict=True, ge=1, le=120)] = 20

    @model_validator(mode="after")
    def receipt_outlives_body(self):
        if self.receipt_days * 24 < self.retention_hours:
            raise ValueError("Receipt retention must cover preview retention")
        return self

    @classmethod
    def from_environment(cls):
        import os
        prefix = "ASSISTANT_PROPOSAL_"
        return cls(**{key:int(os.environ[prefix+key.upper()]) for key in cls.model_fields if prefix+key.upper() in os.environ})


def erase_owner_previews(db, owner, now):
    """Caller holds the User lock and owns the logout transaction."""
    return db.execute(update(AssistantEditProposal).where(AssistantEditProposal.owner_user_id == owner,
        AssistantEditProposal.erased_at.is_(None)).values(payload_json=None, erased_at=now, erasure_reason="logout")).rowcount


def expire_previews(db, limit=200):
    """Bounded maintenance; skip rows currently used by an owned command."""
    if type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError("Invalid preview cleanup batch")
    table = AssistantEditProposal
    expired = list(db.scalars(select(table.proposal_id).where(table.erased_at.is_(None), table.expires_at <= func.clock_timestamp())
        .order_by(table.expires_at, table.proposal_id).limit(limit).with_for_update(skip_locked=True)))
    if expired:
        db.execute(update(table).where(table.proposal_id.in_(expired)).values(payload_json=None, erased_at=func.clock_timestamp(), erasure_reason="expired"))
    receipts = list(db.scalars(select(table.proposal_id).where(table.receipt_expires_at <= func.clock_timestamp())
        .order_by(table.receipt_expires_at, table.proposal_id).limit(limit).with_for_update(skip_locked=True)))
    if receipts:
        db.execute(delete(table).where(table.proposal_id.in_(receipts)))
    db.commit()
    return {"bodies":len(expired), "receipts":len(receipts)}


class ProposalStore:
    def __init__(self, db, policy=None):
        # Cleanup/logout helpers must remain usable by workers without the API's
        # authentication or storage configuration. Artifact verification also
        # needs no editor service; load it only for canonical board operations.
        self.db, self.policy = db, policy or ProposalSettings.from_environment()
        self._service = None

    @property
    def service(self):
        if self._service is None:
            from server.services.pcb_service import PcbService
            self._service = PcbService(self.db)
        return self._service

    def clock(self):
        return self.db.scalar(select(func.clock_timestamp())).astimezone(timezone.utc)

    def board(self, identifier, user, *, lock=False):
        def query():
            return select(PcbBoard).join(Project, Project.project_id == PcbBoard.project_id).where(PcbBoard.board_id == identifier, Project.owner_user_id == user)
        board = self.db.scalar(query().execution_options(populate_existing=True))
        if board is None:
            raise HTTPException(404, "Board not found")
        if lock:
            if self.db.scalar(select(User.user_id).where(User.user_id == user).with_for_update()) is None:
                raise HTTPException(404, "Board not found")
            project = self.db.scalar(select(Project.project_id).where(Project.project_id == board.project_id, Project.owner_user_id == user).with_for_update())
            if project is None:
                raise HTTPException(404, "Board not found")
            board = self.db.scalar(query().where(PcbBoard.project_id == project).with_for_update(of=PcbBoard).execution_options(populate_existing=True))
            if board is None:
                raise HTTPException(404, "Board not found")
        return board

    def owned(self, identifier, user, *, body=False, lock=False):
        table = AssistantEditProposal
        query = select(table).join(Project, Project.project_id == table.project_id).join(PcbBoard,
            (PcbBoard.board_id == table.board_id) & (PcbBoard.project_id == table.project_id)).where(
            table.proposal_id == identifier, table.owner_user_id == user, Project.owner_user_id == user)
        row = self.db.scalar(query.execution_options(populate_existing=True))
        if row is None:
            raise HTTPException(404, "Proposal not found")
        if lock:
            self.board(row.board_id, user, lock=True)
            lock_source(self.db,row)
            query = query.with_for_update(of=table)
        if body:
            query = query.options(undefer(table.payload_json))
        row = self.db.scalar(query.execution_options(populate_existing=True))
        if row is None:
            raise HTTPException(404, "Proposal not found")
        return row

    def summary(self, row, now, transactions=None, sources=None):
        transaction=transactions.get(row.proposal_id) if transactions is not None else self.db.scalar(select(AssistantEditTransaction.transaction_id).where(
            AssistantEditTransaction.proposal_id==row.proposal_id,AssistantEditTransaction.owner_user_id==row.owner_user_id,
            AssistantEditTransaction.project_id==row.project_id,AssistantEditTransaction.board_id==row.board_id))
        status = "committed" if transaction is not None else row.erasure_reason or ("expired" if row.expires_at <= now else "draft")
        source=source_from_row(row)
        if status=="draft" and source is not None:
            status=(source_states(self.db,[row.proposal_id],now) if sources is None else sources).get(row.proposal_id,"source_unavailable")
        return {"schema":"edit_proposal_receipt/1", "proposal_id":str(row.proposal_id), "client_request_id":str(row.client_request_id),
                "board_id":str(row.board_id), "project_id":str(row.project_id), "base_revision_id":str(row.base_revision_id),
                "base_revision":row.base_revision, "request_sha256":row.request_sha256, "base_sha256":row.base_sha256,
                "preview_sha256":row.preview_sha256, "payload_sha256":row.payload_sha256, "payload_bytes":row.payload_bytes,
                "operation_count":row.operation_count, "change_count":row.change_count, "status":status,"transaction_id":str(transaction) if transaction else None,
                "source":source.model_dump(mode="json") if source else None,
                "transaction_kind":row.transaction_kind,"source_transaction_id":str(row.source_transaction_id) if row.source_transaction_id else None,
                "created_at":row.created_at.isoformat(), "expires_at":row.expires_at.isoformat(),
                "receipt_expires_at":row.receipt_expires_at.isoformat()}

    def artifact(self, row, now):
        if row.erased_at is not None or row.expires_at <= now:
            raise HTTPException(410, "Proposal preview is no longer retained; its request receipt cannot be replayed")
        if source_from_row(row) is not None and source_states(self.db,[row.proposal_id],now).get(row.proposal_id,"source_unavailable")=="source_unavailable":
            if self.db.scalar(select(AssistantEditTransaction.transaction_id).where(AssistantEditTransaction.proposal_id==row.proposal_id)) is None:
                raise HTTPException(410,{"code":"source_unavailable"})
        try:
            raw = row.payload_json.encode("utf-8")
            if len(raw) != row.payload_bytes or hashlib.sha256(raw).hexdigest() != row.payload_sha256:
                raise ValueError()
            value = json.loads(raw)
            expected = {"schema":"edit_proposal/1", "proposal_id":str(row.proposal_id), "owner_user_id":str(row.owner_user_id),
                "project_id":str(row.project_id), "board_id":str(row.board_id), "base_revision_id":str(row.base_revision_id),
                "base_revision":row.base_revision, "request_sha256":row.request_sha256,
                "base_sha256":row.base_sha256, "preview_sha256":row.preview_sha256}
            if any(value[key] != item for key,item in expected.items()):
                raise ValueError()
            source=source_from_row(row)
            if value.get("source")!=(source.model_dump(mode="json") if source else None):raise ValueError()
            kind=value.get("transaction_kind","edit")
            source=value.get("source_transaction_id")
            if kind!=row.transaction_kind or source!=(str(row.source_transaction_id) if row.source_transaction_id else None):raise ValueError()
            prepared=validate_undo_operation(value["prepared_operations"]) if kind=="undo" else validate_prepared(value["prepared_operations"])
            if content_hash(value["preview"]) != row.preview_sha256 or len(value["changes"]) != row.change_count or len(prepared) != row.operation_count:
                raise ValueError()
            if "checks_sha256" in value and value["checks_sha256"]!=content_hash(value["checks"]):raise ValueError()
            return row.payload_json
        except (ValueError, TypeError, KeyError, AttributeError):
            raise HTTPException(500, "Saved proposal failed integrity checks") from None

    def capacity(self, user, project, now, added_bytes=0):
        table = AssistantEditProposal
        alive = (table.erased_at.is_(None)) & (table.expires_at > now)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        values = self.db.execute(select(*[expr for predicate in (table.owner_user_id == user, table.project_id == project)
            for expr in (func.count().filter(predicate & alive), func.coalesce(func.sum(table.payload_bytes).filter(predicate & alive),0),
                         func.count().filter(predicate & (table.created_at >= today)))])
            .where(or_(table.owner_user_id == user, table.project_id == project))).one()
        for offset, records, size, daily in [(0,self.policy.user_records,self.policy.user_bytes,self.policy.user_daily),
                                           (3,self.policy.project_records,self.policy.project_bytes,self.policy.project_daily)]:
            if values[offset] >= records or values[offset+1] + added_bytes > size or values[offset+2] >= daily:
                raise HTTPException(429, "Proposal preview storage or daily admission limit reached", headers={"Retry-After":"60"})

    def base_artifact(self,identifier,user):
        row=self.owned(identifier,user,body=True)
        self.artifact(row,self.clock())
        revision=self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.revision_id==row.base_revision_id,
            PcbBoardRevision.board_id==row.board_id,PcbBoardRevision.revision==row.base_revision))
        if revision is None:raise HTTPException(500,"Proposal base revision failed integrity checks")
        raw=canonical_json(to_payload(from_payload(revision.canonical_payload)))
        if hashlib.sha256(raw.encode("utf-8")).hexdigest()!=row.base_sha256:
            raise HTTPException(500,"Proposal base revision failed integrity checks")
        return row,raw

    def changes(self, identifier, user, *, offset=0, limit=50):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise HTTPException(422, "Invalid change page")
        row = self.owned(identifier,user,body=True)
        changes = json.loads(self.artifact(row,self.clock()))["changes"]
        if offset > len(changes):
            raise HTTPException(422, "Change offset exceeds the preview")
        return {"proposal_id":str(identifier), "payload_sha256":row.payload_sha256, "total":len(changes), "offset":offset,
                "changes":changes[offset:offset+limit], "next_offset":offset+limit if offset+limit < len(changes) else None}

    def change(self, identifier, user, index):
        row = self.owned(identifier,user,body=True)
        artifact = json.loads(self.artifact(row,self.clock()))
        if type(index) is not int or not 0 <= index < len(artifact["changes"]):
            raise HTTPException(404, "Proposal change not found")
        revision = self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.revision_id == row.base_revision_id,
            PcbBoardRevision.board_id == row.board_id, PcbBoardRevision.revision == row.base_revision))
        if revision is None:
            raise HTTPException(500, "Proposal base revision failed integrity checks")
        before = to_payload(from_payload(revision.canonical_payload))
        if content_hash(before) != row.base_sha256:
            raise HTTPException(500, "Proposal base revision failed integrity checks")
        change = artifact["changes"][index]

        def value(snapshot, expected):
            if expected is None:
                return None
            path = change["path"]
            result = snapshot[path[0]]
            if len(path) == 2:
                result = [item["id"] for item in result] if path[1] == "$order" else next(item for item in result if item["id"] == path[1])
            if content_hash(result) != expected:
                raise ValueError()
            return result

        try:
            return {"proposal_id":str(identifier), "payload_sha256":row.payload_sha256, "index":index, "change":change,
                    "before":value(before,change["before_sha256"]), "after":value(artifact["preview"],change["after_sha256"])}
        except (KeyError, TypeError, StopIteration, ValueError):
            raise HTTPException(500, "Proposal change failed integrity checks") from None

    def create(self, board_id, user, request):
        request = CreateProposalRequest.model_validate(request.model_dump(mode="python", exclude_unset=True, warnings=False))
        board = self.board(board_id, user, lock=True)
        request_digest = request_hash(request, project_id=board.project_id, board_id=board.board_id)
        return self.admit(board,user,request,request_digest,lambda identifier:build_preview(self.service,board,user,identifier,request))

    def admit(self,board,user,request,request_digest,builder,*,kind="edit",source_transaction_id=None,source=None,commit=True):
        """Shared locked admission, retention and request namespace for edit/undo."""
        row = self.db.scalar(select(AssistantEditProposal).where(AssistantEditProposal.owner_user_id == user,
            AssistantEditProposal.client_request_id == request.client_request_id))
        now = self.clock()
        if row is not None:
            if row.board_id != board.board_id or row.project_id != board.project_id or row.request_sha256 != request_digest or source_from_row(row)!=source:
                raise HTTPException(409, "Proposal request ID was used for different input")
            # Recovery returns the original receipt even after staleness/erasure.
            # It must never regenerate commands or allocate new operation IDs.
            result = self.summary(row, now)
            if commit:self.db.commit()
            return result
        self.capacity(user, board.project_id, now)
        identifier = uuid.uuid4()
        artifact = builder(identifier)
        now = self.clock()
        self.capacity(user, board.project_id, now, artifact.payload_bytes)
        row = AssistantEditProposal(proposal_id=identifier, owner_user_id=user, client_request_id=request.client_request_id,
            transaction_kind=kind,source_transaction_id=source_transaction_id,
            **({column:getattr(source,name) for name,column in SOURCE_COLUMNS.items()} if source else {}),
            project_id=board.project_id, board_id=board.board_id, base_revision_id=request.expected_revision_id,
            base_revision=self.service.revision_for_board(board).revision,
            request_sha256=artifact.request_sha256, base_sha256=artifact.base_sha256, preview_sha256=artifact.preview_sha256,
            payload_json=artifact.payload_json, payload_sha256=artifact.payload_sha256, payload_bytes=artifact.payload_bytes,
            operation_count=artifact.operation_count, change_count=artifact.change_count, created_at=now,
            expires_at=now+timedelta(hours=self.policy.retention_hours), receipt_expires_at=now+timedelta(days=self.policy.receipt_days))
        self.db.add(row)
        self.db.flush()
        result = self.summary(row, now,sources={row.proposal_id:"pending_source"} if source else None)
        if commit:self.db.commit()
        return result

    def dismiss(self, identifier, user, payload_sha256):
        row = self.owned(identifier, user, lock=True)
        if row.payload_sha256 != payload_sha256:
            raise HTTPException(409, "Proposal receipt does not match the immutable preview")
        now = self.clock()
        from .proposal_authorization import revoke_proposal_approvals
        revoke_proposal_approvals(self.db,row,now)
        if row.erased_at is None:
            row.payload_json, row.erased_at, row.erasure_reason = None, now, "expired" if row.expires_at <= now else "dismissed"
            self.db.flush()
        result = self.summary(row, now)
        self.db.commit()
        return result

    def page(self, board_id, user, before=None, limit=10):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise HTTPException(422, "Page size must be between 1 and 20")
        board = self.board(board_id, user)
        table = AssistantEditProposal
        query = select(table).join(Project, Project.project_id == table.project_id).join(PcbBoard,
            (PcbBoard.board_id == table.board_id) & (PcbBoard.project_id == table.project_id)).where(
            table.board_id == board.board_id, table.project_id == board.project_id, table.owner_user_id == user, Project.owner_user_id == user)
        if before is not None:
            pivot = self.owned(before, user)
            if pivot.board_id != board_id or pivot.project_id != board.project_id:
                raise HTTPException(404, "Proposal page cursor not found")
            query = query.where(tuple_(table.created_at,table.proposal_id) < tuple_(pivot.created_at,pivot.proposal_id))
        rows = list(self.db.scalars(query.order_by(table.created_at.desc(), table.proposal_id.desc()).limit(limit+1)))
        now = self.clock()
        identifiers=[row.proposal_id for row in rows[:limit]]
        transactions={item.proposal_id:item.transaction_id for item in self.db.execute(select(AssistantEditTransaction.proposal_id,AssistantEditTransaction.transaction_id).where(
            AssistantEditTransaction.proposal_id.in_(identifiers),AssistantEditTransaction.owner_user_id==user,
            AssistantEditTransaction.board_id==board_id,AssistantEditTransaction.project_id==board.project_id))} if identifiers else {}
        sources=source_states(self.db,[row.proposal_id for row in rows[:limit] if row.source_message_id is not None and row.proposal_id not in transactions],now)
        return {"schema":"edit_proposals/1", "board_id":str(board_id), "proposals":[self.summary(row,now,transactions,sources) for row in rows[:limit]],
                "next_cursor":str(rows[limit-1].proposal_id) if len(rows)>limit else None}
