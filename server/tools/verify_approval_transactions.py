"""Real owned approval consumption, rollback and concurrent publication checks.

Only fresh QA records are used. Credentials stay in memory and are never
reported. This gate exercises real saved-revision post-checks and does not claim proposal UI coverage.
"""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import undefer

from analysis_qa import Api
from browser_qa import run_browser
from server.assistant.proposal_authorization import ApprovalStore, ApprovePreviewRequest, CommitPreviewRequest, close_approval
from server.assistant.proposal_operations import CreateProposalRequest
from server.assistant.proposal_store import ProposalStore
from server.assistant.proposal_postchecks import PostCheckSettings, artifact as check_artifact, claim, finish, run_child
from server.database import SessionLocal
from server.domain.board_changes import content_hash
from server.models import AssistantEditApproval, AssistantEditAuditEvent, AssistantEditPostCheck, AssistantEditTransaction, PcbBoard, PcbBoardArchiveJob, PcbBoardRevision, ValidationRun


def expect_http(status,function):
    try:function()
    except HTTPException as error:assert error.status_code==status,(error.status_code,status)
    else:raise AssertionError(f"Expected HTTP {status}")


def verify():
    api=Api();owner,other=api.register(),api.register()
    user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    foreign=uuid.UUID(api.request("/auth/me",token=other)["user_id"])
    project=api.request("/projects",{"name":"Approval atomicity QA","description":"Real approval consumption"},owner,201)
    board=api.request(f"/projects/{project['project_id']}/boards",{"name":"Approved placement QA","width_nm":100_000_000,"height_nm":80_000_000},owner,201)
    board_id,base_id=uuid.UUID(board["board_id"]),uuid.UUID(board["revision_id"])
    client_id=uuid.uuid4()
    with SessionLocal() as db:
        previews=ProposalStore(db)
        source=previews.service.revision_for_board(previews.board(board_id,user)).canonical_payload
        request=CreateProposalRequest(client_request_id=uuid.uuid4(),expected_revision_id=base_id,rationale="Inspect an explicitly requested QA placement",
            expected_benefit="Verify exact authorization and atomicity; no engineering benefit claimed",risks=["No SPICE or thermal scenario was executed"],
            operations=[{"type":"place_component","payload":{"component_id":str(uuid.uuid4()),"definition_id":source["component_definitions"][0]["id"],
                "footprint_id":source["footprint_definitions"][0]["id"],"reference":"R1","position":{"x":30_000_001,"y":40_000_003}}}])
        receipt=previews.create(board_id,user,request)
        proposal=uuid.UUID(receipt["proposal_id"])
        artifact=json.loads(previews.artifact(previews.owned(proposal,user,body=True),previews.clock()))
        approval_request=ApprovePreviewRequest(client_request_id=uuid.uuid4(),expected_revision_id=base_id,payload_sha256=receipt["payload_sha256"],checks_sha256=content_hash(artifact["checks"]),acknowledge_risks=True)
        approvals=ApprovalStore(db)
        expect_http(409,lambda:approvals.approve(proposal,user,approval_request.model_copy(update={"checks_sha256":"0"*64})))
        db.rollback()
        try:
            with patch("server.assistant.proposal_authorization.event"):
                approvals.approve(proposal,user,approval_request)
        except IntegrityError as error:
            assert getattr(error.orig.diag,"constraint_name",None)=="ck_edit_approval_audit"
            db.rollback()
        else:raise AssertionError("Database accepted approval without issuance audit")
        first=approvals.approve(proposal,user,approval_request)
        second=approvals.approve(proposal,user,approval_request)
        first_id=uuid.UUID(first["approval_id"])
        assert first_id==uuid.UUID(second["approval_id"]) and first["approval_token"]==second["approval_token"]
        def recover_approval():
            with SessionLocal() as other_db:return ApprovalStore(other_db).approve(proposal,user,approval_request)
        with ThreadPoolExecutor(max_workers=4) as pool:recovered_grants=list(pool.map(lambda _:recover_approval(),range(4)))
        assert all(value["approval_id"]==first["approval_id"] and value["approval_token"]==first["approval_token"] for value in recovered_grants)
        assert db.scalar(select(func.count()).select_from(AssistantEditApproval).where(AssistantEditApproval.proposal_id==proposal))==1
        expect_http(409,lambda:approvals.approve(proposal,user,approval_request.model_copy(update={"checks_sha256":"0"*64})))
        db.rollback()
        rotated=approvals.approve(proposal,user,approval_request.model_copy(update={"client_request_id":uuid.uuid4()}))
        approval_id=uuid.UUID(rotated["approval_id"])
        assert approval_id!=first_id and rotated["approval_token"]!=first["approval_token"]
        old=db.get(AssistantEditApproval,first_id)
        assert old.closed_reason=="replaced" and old.token_digest is None
        body=CommitPreviewRequest(client_request_id=client_id,approval_id=approval_id,expected_revision_id=base_id,payload_sha256=receipt["payload_sha256"],approval_token=rotated["approval_token"])
        expect_http(403,lambda:approvals.stage_commit(proposal,user,body.model_copy(update={"approval_token":None})))
        db.rollback()
        wrong=CommitPreviewRequest(**{**body.model_dump(mode="python"),"approval_token":"X"*43})
        expect_http(403,lambda:approvals.stage_commit(proposal,user,wrong))
        db.rollback()
        expect_http(404,lambda:approvals.stage_commit(proposal,foreign,body))
        db.rollback()
        transaction=approvals.stage_commit(proposal,user,body)
        staged_tx,staged_revision=transaction.transaction_id,transaction.committed_revision_id
        assert db.get(AssistantEditApproval,approval_id).closed_reason=="consumed"
        assert db.get(AssistantEditPostCheck,staged_tx).status=="pending"
        with SessionLocal() as observer:
            untouched=observer.scalar(select(AssistantEditApproval).options(undefer(AssistantEditApproval.token_digest)).where(AssistantEditApproval.approval_id==approval_id))
            assert untouched.closed_at is None and untouched.token_digest==hashlib.sha256(rotated["approval_token"].encode()).hexdigest()
            assert observer.get(AssistantEditTransaction,staged_tx) is None
            assert observer.get(PcbBoardRevision,staged_revision) is None
            assert observer.get(PcbBoard,board_id).current_revision==1
            assert observer.scalar(select(func.count()).select_from(ValidationRun).where(ValidationRun.board_revision_id==staged_revision))==0
            assert observer.scalar(select(func.count()).select_from(PcbBoardArchiveJob).where(PcbBoardArchiveJob.board_revision_id==staged_revision))==0
        db.rollback()
        assert db.get(AssistantEditTransaction,staged_tx) is None
        assert db.get(PcbBoardRevision,staged_revision) is None
        assert db.get(AssistantEditApproval,approval_id).closed_at is None
        # The database independently prevents committing consumed-only state.
        try:
            row=db.scalar(select(AssistantEditApproval).where(AssistantEditApproval.approval_id==approval_id).with_for_update())
            close_approval(db,row,"consumed",previews.clock())
            db.commit()
        except IntegrityError as error:
            assert getattr(error.orig.diag,"constraint_name",None)=="ck_edit_consumption_binding"
            db.rollback()
        else:raise AssertionError("Database accepted approval consumption without publication")
        try:
            partial=approvals.stage_commit(proposal,user,body)
            db.execute(delete(AssistantEditPostCheck).where(AssistantEditPostCheck.transaction_id==partial.transaction_id))
            db.commit()
        except IntegrityError as error:
            assert getattr(error.orig.diag,"constraint_name",None)=="ck_edit_consumption_binding"
            db.rollback()
        else:raise AssertionError("Database accepted publication without post-check work")

    def publish():
        with SessionLocal() as db:return ApprovalStore(db).commit(proposal,user,body)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:publish(),range(2)))
    assert results[0]["transaction_id"]==results[1]["transaction_id"]
    result=results[0]
    transaction_id=uuid.UUID(result["transaction_id"])
    revision_id=uuid.UUID(result["committed_revision_id"])
    with SessionLocal() as db:
        approvals=ApprovalStore(db)
        previews=approvals.previews
        row=approvals.owned_transaction(transaction_id,user)
        assert db.scalar(select(func.count()).select_from(AssistantEditTransaction).where(AssistantEditTransaction.proposal_id==proposal))==1
        assert db.scalar(select(func.count()).select_from(ValidationRun).where(ValidationRun.board_revision_id==revision_id))==1
        assert db.scalar(select(func.count()).select_from(PcbBoardArchiveJob).where(PcbBoardArchiveJob.board_revision_id==revision_id))==1
        assert db.scalar(select(func.count()).select_from(AssistantEditAuditEvent).where(AssistantEditAuditEvent.transaction_id==transaction_id,AssistantEditAuditEvent.kind=="committed"))==1
        assert db.get(AssistantEditApproval,approval_id).token_digest is None
        audit_row,audit=approvals.audit(transaction_id,user)
        assert hashlib.sha256(audit.encode()).hexdigest()==audit_row.audit_sha256
        assert second["approval_token"] not in audit and first["approval_token"] not in audit
        expected=artifact["preview"];expected["revision"]=2
        assert db.get(PcbBoardRevision,revision_id).canonical_payload==expected
        expect_http(404,lambda:approvals.owned_transaction(transaction_id,foreign))
        for table,key,changes in [(AssistantEditTransaction,AssistantEditTransaction.transaction_id,{"request_sha256":"0"*64}),
                                  (AssistantEditApproval,AssistantEditApproval.approval_id,{"payload_sha256":"0"*64})]:
            try:
                with db.begin_nested():db.execute(update(table).where(key==(transaction_id if table is AssistantEditTransaction else approval_id)).values(**changes))
            except DBAPIError:pass
            else:raise AssertionError("Database accepted authorization/audit rewriting")
        db.rollback()
        try:
            db.execute(delete(AssistantEditTransaction).where(AssistantEditTransaction.transaction_id==transaction_id))
            db.commit()
        except IntegrityError as error:
            assert getattr(error.orig.diag,"constraint_name",None)=="ck_edit_transaction_erasure"
            db.rollback()
        else:raise AssertionError("Database accepted standalone committed history erasure")
        recovered=approvals.commit(proposal,user,body.model_copy(update={"approval_token":None}))
        assert recovered["transaction_id"]==str(transaction_id)
        expect_http(409,lambda:approvals.approve(proposal,user,approval_request.model_copy(update={"client_request_id":uuid.UUID(rotated["client_request_id"])})))
        expect_http(409,lambda:approvals.stage_commit(proposal,user,body.model_copy(update={"payload_sha256":"0"*64})))
        db.rollback()
        # Publish a separate QA edit and claim its post-check in the caller's
        # transaction. The claim commits first, then loads its saved source;
        # the real child executes only after that committed revision exists.
        current=db.get(PcbBoard,board_id)
        base=ApprovalStore(db).previews.service.revision_for_board(current)
        fresh=previews.create(board_id,user,CreateProposalRequest(client_request_id=uuid.uuid4(),expected_revision_id=base.revision_id,
            rationale="Exercise actual leased post-check execution",expected_benefit="Verify result fencing; no engineering benefit claimed",risks=["SPICE and thermal are not run"],
            operations=[{"type":"set_rule","payload":{"rule":"min_trace_width_nm","value_nm":200_003}}]))
        fresh_id=uuid.UUID(fresh["proposal_id"])
        source=json.loads(previews.artifact(previews.owned(fresh_id,user,body=True),previews.clock()))
        grant=approvals.approve(fresh_id,user,ApprovePreviewRequest(client_request_id=uuid.uuid4(),expected_revision_id=base.revision_id,payload_sha256=fresh["payload_sha256"],checks_sha256=source["checks_sha256"],acknowledge_risks=True))
        fresh_body=CommitPreviewRequest(client_request_id=uuid.uuid4(),approval_id=uuid.UUID(grant["approval_id"]),expected_revision_id=base.revision_id,payload_sha256=fresh["payload_sha256"],approval_token=grant["approval_token"])
        staged=approvals.stage_commit(fresh_id,user,fresh_body)
        checked_id=staged.transaction_id
        policy=PostCheckSettings(timeout_seconds=15)
        task=claim(db,policy,checked_id)
        assert task is not None and not task.get("terminalized")
        assert not finish(db,{**task,"lease_token":uuid.uuid4()},policy,result="{}")
        text=run_child(task,policy)
        assert finish(db,task,policy,result=text)
        assert not finish(db,task,policy,result=text)
        checked=approvals.owned_transaction(checked_id,user)
        check_row,saved_check=check_artifact(db,checked)
        assert saved_check==text and json.loads(text)["phase"]=="post_commit"
        assert json.loads(text)["revision_id"]==str(checked.committed_revision_id)
        assert hashlib.sha256(text.encode()).hexdigest()==check_row.result_sha256
        final_recovery=approvals.commit(proposal,user,body.model_copy(update={"approval_token":None}))
        assert final_recovery["transaction_id"]==str(transaction_id) and final_recovery["is_current"] is False
    return {"verification":"passed","board_id":str(board_id),"proposal_id":str(proposal),"approval_id":str(approval_id),
        "transaction_id":str(transaction_id),"committed_revision_id":str(revision_id),"old_grant_rotated":True,"missing_wrong_and_foreign_credentials_denied":True,
        "uncommitted_consumption_private":True,"complete_publication_and_consumption_rollback":True,"database_rejects_consumption_without_transaction":True,
        "concurrent_requests_single_commit":True,"immutable_audit_and_inverse_bound":True,"result_recovery_without_credential_reuse":True,
        "missing_postcheck_rolls_back_publication":True,"missing_issuance_audit_rejected":True,"standalone_committed_history_erasure_rejected":True,"real_child_postcheck_on_saved_revision":True,"wrong_and_replayed_lease_results_rejected":True,
        "post_checks":final_recovery["post_checks"]["status"],"fenced_postcheck_transaction_id":str(checked_id),"fenced_postcheck_status":"completed",
        "proposal_ui_tested":False,"inference_used":False}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser",action="store_true")
    parser.add_argument("--browser-only",action="store_true",help="Run host browser checks after running the native gate in the Docker API image")
    args=parser.parse_args()
    result={"verification":"passed","scope":"browser_only","native_phase":"not_run","inference_used":False} if args.browser_only else verify()
    if args.browser or args.browser_only:
        root=Path(__file__).resolve().parents[2]
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
        report=root/"client/test-results/approval-workflow-report.json"
        environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
        node=shutil.which("node");assert node,"Node and Chrome are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/approval-workflow.spec.ts","--workers=1","--output=test-results/approval-workflow-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=360)
        stats=json.loads(report.read_bytes())["stats"]
        assert stats["expected"]==2 and stats["unexpected"]==0 and stats["skipped"]==0
        result["real_browser_approval_and_postcheck_workflows"]=2
    print(json.dumps(result,indent=2))
