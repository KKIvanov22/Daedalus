"""CLI-only rollback fault injection for a fresh QA analysis authorization.

Input is private process stdin; no token or design data is logged. The actual
canonical commit is staged with its exact approval, its audit acknowledgement
is deliberately corrupted, and PostgreSQL must reject the write. Always rolls
back. There is no HTTP route and no inference or model tool.
"""
import hashlib
import json
import sys
import uuid

from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from server.assistant.proposal_authorization import ApprovalStore, CommitPreviewRequest
from server.database import SessionLocal
from server.domain.board_changes import canonical_json
from server.models import AssistantEditApproval, AssistantEditTransaction, PcbBoard, User


def main():
    raw=sys.stdin.buffer.read(8193)
    if len(raw)>8192:raise ValueError("QA envelope exceeds its bounded input")
    value=json.loads(raw)
    if set(value)!={"owner_id","proposal_id","commit"}:raise ValueError("Unsupported QA envelope")
    owner,proposal=uuid.UUID(value["owner_id"]),uuid.UUID(value["proposal_id"])
    body=CommitPreviewRequest.model_validate(value["commit"])
    with SessionLocal() as db:
        user=db.get(User,owner)
        if user is None or not user.username.startswith("bound_analysis_"):raise ValueError("Only fresh bound-analysis QA accounts are accepted")
        store=ApprovalStore(db);row=store.previews.owned(proposal,owner)
        before=db.get(PcbBoard,row.board_id).current_revision
        def corrupt(session,context,instances):
            for item in session.new:
                if isinstance(item,AssistantEditTransaction) and item.proposal_id==proposal:
                    audit=json.loads(item.audit_json)
                    if not audit.get("analysis_acknowledgements"):raise ValueError("QA needs an actually acknowledged analysis")
                    audit["analysis_acknowledgements"]=[];item.audit_json=canonical_json(audit)
                    item.audit_bytes=len(item.audit_json.encode());item.audit_sha256=hashlib.sha256(item.audit_json.encode()).hexdigest()
        event.listen(db,"before_flush",corrupt)
        try:
            try:store.stage_commit(proposal,owner,body)
            except IntegrityError as error:
                if getattr(getattr(error.orig,"diag",None),"constraint_name",None)!="ck_edit_analysis_audit":raise
            else:raise AssertionError("PostgreSQL accepted an audit without its actual analysis acknowledgements")
        finally:
            db.rollback();event.remove(db,"before_flush",corrupt)
        assert db.get(PcbBoard,row.board_id).current_revision==before
        assert db.get(AssistantEditApproval,body.approval_id).closed_at is None
    print(json.dumps({"verification":"passed","actual_audit_acknowledgement_guard":True,"staged_revision_and_approval_consumption_rolled_back":True}))


if __name__=="__main__":
    try:main()
    except Exception as error:
        detail={"error":type(error).__name__}
        constraint=getattr(getattr(getattr(error,"orig",None),"diag",None),"constraint_name",None)
        if constraint:detail["constraint"]=constraint
        print(json.dumps(detail),file=sys.stderr);raise SystemExit(1) from None
