"""Real protected undo publication/rollback; run native checks in the API image.

Use --browser-only on the host after the Docker native gate. Only fresh QA
accounts and boards are used. No inference, credentials or tokens are reported.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from analysis_qa import Api
from browser_qa import run_browser
from server.assistant.proposal_authorization import ApprovalStore, ApprovePreviewRequest, CommitPreviewRequest
from server.assistant.proposal_operations import CreateProposalRequest
from server.assistant.proposal_undo import UndoProposalRequest, create_undo
from server.database import SessionLocal
from server.domain.board_changes import content_hash
from server.models import AssistantEditApproval, AssistantEditPostCheck, AssistantEditProposal, AssistantEditTransaction, PcbBoard, PcbBoardArchiveJob, PcbBoardRevision, ValidationRun
from server.services.pcb_service import StaleRevisionError


def expect_http(status,call):
    try:call()
    except HTTPException as error:assert error.status_code==status,(error.status_code,status)
    else:raise AssertionError(f"Expected HTTP {status}")


def authorize(store,receipt,user):
    identifier=uuid.UUID(receipt["proposal_id"])
    artifact=json.loads(store.previews.artifact(store.previews.owned(identifier,user,body=True),store.previews.clock()))
    grant=store.approve(identifier,user,ApprovePreviewRequest(client_request_id=uuid.uuid4(),expected_revision_id=receipt["base_revision_id"],payload_sha256=receipt["payload_sha256"],
        checks_sha256=artifact["checks_sha256"],acknowledge_risks=True))
    body=CommitPreviewRequest(client_request_id=uuid.uuid4(),approval_id=grant["approval_id"],expected_revision_id=receipt["base_revision_id"],
        payload_sha256=receipt["payload_sha256"],approval_token=grant["approval_token"])
    return identifier,artifact,body


def wait_checks(identifier,user):
    deadline=time.monotonic()+70
    while time.monotonic()<deadline:
        with SessionLocal() as db:
            store=ApprovalStore(db)
            result=store.response(store.owned_transaction(identifier,user))
            if result["post_checks"]["status"]=="completed":return result
            assert result["post_checks"]["status"]!="failed",result["post_checks"]["error_code"]
        time.sleep(1)
    raise AssertionError("Actual post-check worker did not complete")


def verify():
    api=Api();owner,other=api.register(),api.register()
    user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    foreign=uuid.UUID(api.request("/auth/me",token=other)["user_id"])
    project=api.request("/projects",{"name":"Protected undo QA","description":"Exact inverse, explicit authorization and rollback"},owner,201)
    board=api.request(f"/projects/{project['project_id']}/boards",{"name":"Undo board","width_nm":100_000_000,"height_nm":80_000_000},owner,201)
    board_id,base_id=uuid.UUID(board["board_id"]),uuid.UUID(board["revision_id"])
    with SessionLocal() as db:
        store=ApprovalStore(db)
        initial=db.get(PcbBoardRevision,base_id).canonical_payload
        receipt=store.previews.create(board_id,user,CreateProposalRequest(client_request_id=uuid.uuid4(),expected_revision_id=base_id,
            rationale="Inspect exact nanometre placement and rule change",expected_benefit="Explicit QA geometry only",risks=["SPICE and thermal not run"],
            operations=[{"type":"place_component","payload":{"component_id":str(uuid.uuid4()),"definition_id":initial["component_definitions"][0]["id"],
                "footprint_id":initial["footprint_definitions"][0]["id"],"reference":"R1","position":{"x":30_000_001,"y":40_000_003}}},
                {"type":"set_rule","payload":{"rule":"min_clearance_nm","value_nm":0}}]))
        identifier,forward,body=authorize(store,receipt,user)
        saved=store.commit(identifier,user,body)
        source_id=uuid.UUID(saved["transaction_id"])
        request=UndoProposalRequest(client_request_id=uuid.uuid4(),expected_revision_id=saved["committed_revision_id"],inverse_sha256=saved["inverse_sha256"],
            rationale="Restore the exact preimage of this saved assistant transaction",expected_benefit="Reverse this explicitly chosen edit",risks=["No SPICE or thermal scenario was run"])
        expect_http(404,lambda:create_undo(store,source_id,foreign,request));db.rollback()
        expect_http(409,lambda:create_undo(store,source_id,user,request.model_copy(update={"inverse_sha256":"0"*64})));db.rollback()
        receipt=create_undo(store,source_id,user,request)
        assert receipt["transaction_kind"]=="undo" and receipt["source_transaction_id"]==str(source_id)
        assert create_undo(store,source_id,user,request)==receipt
        original=store.previews.owned(uuid.UUID(receipt["proposal_id"]),user,body=True)
        values={column.name:getattr(original,column.name) for column in AssistantEditProposal.__table__.columns}
        candidate=json.loads(values["payload_json"])
        candidate["proposal_id"]=str(uuid.uuid4())
        candidate["source_inverse_sha256"]="0"*64
        values.update(proposal_id=uuid.UUID(candidate["proposal_id"]),client_request_id=uuid.uuid4())
        values["payload_json"]=json.dumps(candidate,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
        values["payload_bytes"]=len(values["payload_json"].encode())
        values["payload_sha256"]=hashlib.sha256(values["payload_json"].encode()).hexdigest()
        try:
            with db.begin_nested():db.execute(insert(AssistantEditProposal).values(**values))
        except DBAPIError as error:
            assert "Undo proposal must bind" in error.orig.diag.message_primary
        else:raise AssertionError("Database admitted an inverse with a different protected source hash")
        expect_http(409,lambda:create_undo(store,source_id,user,request.model_copy(update={"rationale":"Different intent"})));db.rollback()
        undo_id,artifact,undo_body=authorize(store,receipt,user)
        assert artifact["preview"]=={**initial,"revision":2}
        assert artifact["source_inverse_sha256"]==saved["inverse_sha256"]
        expect_http(403,lambda:store.stage_commit(undo_id,user,undo_body.model_copy(update={"approval_token":None})));db.rollback()
        staged=store.stage_commit(undo_id,user,undo_body)
        staged_id,revision_id=staged.transaction_id,staged.committed_revision_id
        with SessionLocal() as observer:
            assert observer.get(PcbBoard,board_id).current_revision==2
            assert observer.get(AssistantEditTransaction,staged_id) is None
            assert observer.get(PcbBoardRevision,revision_id) is None
            assert observer.get(AssistantEditApproval,undo_body.approval_id).closed_at is None
            for table,column in [(ValidationRun,ValidationRun.board_revision_id),(PcbBoardArchiveJob,PcbBoardArchiveJob.board_revision_id)]:
                assert observer.scalar(select(func.count()).select_from(table).where(column==revision_id))==0
        db.rollback()
        assert db.get(AssistantEditTransaction,staged_id) is None and db.get(PcbBoardRevision,revision_id) is None
        assert db.get(AssistantEditApproval,undo_body.approval_id).closed_at is None
        try:
            staged=store.stage_commit(undo_id,user,undo_body)
            db.execute(delete(AssistantEditPostCheck).where(AssistantEditPostCheck.transaction_id==staged.transaction_id))
            db.commit()
        except IntegrityError as error:
            assert error.orig.diag.constraint_name=="ck_edit_consumption_binding"
            db.rollback()
        else:raise AssertionError("Database accepted incomplete inverse publication")

    def publish():
        with SessionLocal() as db:return ApprovalStore(db).commit(undo_id,user,undo_body)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:publish(),range(2)))
    assert results[0]["transaction_id"]==results[1]["transaction_id"]
    undone=results[0];undo_tx=uuid.UUID(undone["transaction_id"])
    wait_checks(undo_tx,user)
    with SessionLocal() as db:
        store=ApprovalStore(db)
        row=store.owned_transaction(undo_tx,user)
        assert row.transaction_kind=="undo" and row.source_transaction_id==source_id
        assert db.get(PcbBoardRevision,row.committed_revision_id).canonical_payload=={**initial,"revision":3}
        assert db.get(PcbBoard,board_id).current_revision==3
        audit_row,audit=store.audit(undo_tx,user)
        assert json.loads(audit)["source_transaction_id"]==str(source_id)
        assert hashlib.sha256(audit.encode()).hexdigest()==audit_row.audit_sha256
        for table,column in [(ValidationRun,ValidationRun.board_revision_id),(PcbBoardArchiveJob,PcbBoardArchiveJob.board_revision_id)]:
            assert db.scalar(select(func.count()).select_from(table).where(column==row.committed_revision_id))==1
        try:
            with db.begin_nested():db.execute(update(AssistantEditTransaction).where(AssistantEditTransaction.transaction_id==undo_tx).values(source_transaction_id=undo_tx))
        except DBAPIError:pass
        else:raise AssertionError("Database accepted lineage rewriting")
        db.rollback()
        assert create_undo(store,source_id,user,request)["proposal_id"]==str(undo_id)
        try:create_undo(store,source_id,user,request.model_copy(update={"client_request_id":uuid.uuid4()}))
        except StaleRevisionError:db.rollback()
        else:raise AssertionError("Stale inverse was silently rebased")
        # Undo of an undo requires a fresh preview/grant and creates revision 4.
        reverse_request=request.model_copy(update={"client_request_id":uuid.uuid4(),"expected_revision_id":uuid.UUID(undone["committed_revision_id"]),"inverse_sha256":undone["inverse_sha256"]})
        receipt=create_undo(store,undo_tx,user,reverse_request)
        redo_id,_,redo_body=authorize(store,receipt,user)
        redone=store.commit(redo_id,user,redo_body)
        assert db.get(PcbBoardRevision,uuid.UUID(redone["committed_revision_id"])).canonical_payload=={**forward["preview"],"revision":4}
        recovered=store.commit(undo_id,user,undo_body.model_copy(update={"approval_token":None}))
        assert recovered["transaction_id"]==str(undo_tx) and recovered["is_current"] is False
        # Scope cascades remain valid; this check rolls the whole deletion back.
        db.execute(delete(PcbBoard).where(PcbBoard.board_id==board_id))
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        assert db.get(AssistantEditTransaction,source_id) is None
        db.rollback()
        assert db.get(PcbBoard,board_id) is not None
    wait_checks(uuid.UUID(redone["transaction_id"]),user)
    return {"verification":"passed","board_id":str(board_id),"source_transaction_id":str(source_id),"undo_transaction_id":str(undo_tx),
        "redo_transaction_id":redone["transaction_id"],"exact_preimage_restored":True,"new_revision_per_undo":True,"explicit_approval_required":True,
        "foreign_and_changed_bindings_denied":True,"private_staging_and_complete_rollback":True,"incomplete_publication_rejected":True,
        "concurrent_request_single_publication":True,"immutable_lineage":True,"database_rejects_mismatched_source_hash":True,"stale_new_undo_rejected":True,"original_request_recovered":True,
        "actual_saved_revision_postchecks":"completed","owning_scope_cascade_rollback":"passed","editor_undo_ui_tested":False,"inference_used":False}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-only",action="store_true")
    args=parser.parse_args()
    if args.browser_only:
        root=Path(__file__).resolve().parents[2]
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
        report=root/"client/test-results/undo-workflow-report.json";environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
        node=shutil.which("node");assert node,"Node and Chrome are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/undo-workflow.spec.ts","--workers=1","--output=test-results/undo-workflow-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=240)
        stats=json.loads(report.read_bytes())["stats"];assert stats["expected"]==1 and stats["unexpected"]==0 and stats["skipped"]==0
        result={"verification":"passed","scope":"browser_only","real_browser_undo_workflows":1,"inference_used":False}
    else:result=verify()
    print(json.dumps(result,indent=2))
