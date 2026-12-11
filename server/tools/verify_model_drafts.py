"""Controlled source/lease races against real PostgreSQL and canonical edits.

No model adapter is called. Explicit running QA records exercise the production
admission/approval services; their model label states that inference was not run.
Successful configured-provider model draft evaluation is a separate gate.
"""
from concurrent.futures import ThreadPoolExecutor
import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError

from analysis_qa import Api
from browser_qa import run_browser
from server.api.routers.assistant import MessageRequest
from server.assistant.conversation_retention import RetentionStore
from server.assistant.dcp import AssistantResponse, packet
from server.assistant.model_drafts import ModelDraftScope, ModelDraftStore
from server.assistant.orchestrator import TurnError
from server.assistant.proposal_authorization import ApprovalStore, ApprovePreviewRequest, CommitPreviewRequest
from server.assistant.proposal_source_cleanup import expire_model_sources
from server.assistant.proposal_sources import source_from_row
from server.assistant.proposal_store import ProposalStore
from server.assistant.proposal_wire import proposal_wire_contract
from server.assistant.proposal_tools import ModelDraftTools
from server.assistant.providers import ToolCall
from server.assistant.sessions import SessionStore, digest
from server.database import SessionLocal
from server.jobs import assistant_worker
from server.models import AssistantEditApproval, AssistantEditProposal, AssistantEvent, AssistantMessage, AssistantSession, AssistantToolRun


def rejected(status,action):
    try:action()
    except HTTPException as error:assert error.status_code in status,(error.status_code,status)
    else:raise AssertionError("Expected source authority rejection")


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--browser",action="store_true");args=parser.parse_args()
    api=Api();name="model_source_"+uuid.uuid4().hex[:16]
    email,password=name+"@example.com",secrets.token_urlsafe(32)
    owner=api.request("/auth/register",{"username":name,"email":email,"display_name":"Model origin QA","password":password},expected=201)["access_token"]
    user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    foreign=uuid.UUID(api.request("/auth/me",token=api.register())["user_id"])
    project=api.request("/projects",{"name":"Immutable model origin QA"},owner,201)
    messages=[]
    contract=proposal_wire_contract(["set_rule"])
    arguments=contract.encode({"rationale":"Controlled source admission QA; no inference ran","expected_benefit":"Verify exact transactional behavior only","risks":["No model or engineering analysis ran"],"operations":[{"type":"set_rule","payload":{"rule":"min_clearance_nm","value_nm":0}}]})
    def fixture(label):
        board=api.request(f"/projects/{project['project_id']}/boards",{"name":"Model origin "+label,"width_nm":40_000_000,"height_nm":30_000_000},owner,201)
        session=api.request("/assistant/sessions",{"board_id":board["board_id"],"expected_rev":1,"provider_consent":True},owner,201)
        request=MessageRequest(client_request_id=uuid.uuid4(),expected_rev=1,text="Controlled source fixture; no inference requested").model_dump(mode="json")
        message_id=uuid.uuid4()
        with SessionLocal() as db:
            saved_session=db.get(AssistantSession,uuid.UUID(session["session_id"]))
            db.add(AssistantMessage(message_id=message_id,session_id=saved_session.session_id,client_request_id=uuid.UUID(request["client_request_id"]),board_revision_id=uuid.UUID(board["revision_id"]),
                request_hash=digest(request),request=request,status="running",cancel_requested=False,model="verification/no_inference",usage={},reserved_tokens=0,
                started_at=datetime.now(timezone.utc),lease_expires_at=datetime.now(timezone.utc)+timedelta(minutes=15)))
            db.commit()
            scope=ModelDraftScope(user_id=user,board_id=uuid.UUID(board["board_id"]),revision_id=uuid.UUID(board["revision_id"]),revision=1,message_id=message_id,
                request_sha256=digest(request),model="verification/no_inference",provider_binding=saved_session.provider_binding)
        messages.append(message_id)
        return scope,uuid.UUID(session["session_id"]),ToolCall("source-"+uuid.uuid4().hex,"propose_edit",arguments)
    def create(scope,call):
        with SessionLocal() as db:return packet(ModelDraftStore(db,scope).create(call,["set_rule"]))
    def complete(scope,receipt,*,cite=True):
        response=AssistantResponse(board_id=str(scope.board_id),rev=1,answer_markdown="Controlled QA source completed; no inference ran.",certainty="insufficient_evidence",
            evidence_ids=[receipt["source"]["call_id"]] if cite else [],highlights=[],actions=[],limitations=["No model or engineering analysis ran"],proposal_id=receipt["proposal_id"] if cite else None)
        assistant_worker.finish(scope.message_id,response=response)
    try:
        scope,session_id,call=fixture("atomic")
        with SessionLocal() as db:
            with db.begin_nested() as savepoint:
                staged=ModelDraftStore(db,scope).stage(call,["set_rule"])
                identifier=uuid.UUID(staged.data["proposal"]["proposal_id"])
                with SessionLocal() as other:assert other.get(AssistantEditProposal,identifier) is None
                savepoint.rollback()
            db.commit()
            assert db.get(AssistantEditProposal,identifier) is None
            assert db.scalar(select(AssistantToolRun.tool_run_id).where(AssistantToolRun.message_id==scope.message_id)) is None
        # A draft without its trace must fail at the deferred database boundary.
        with SessionLocal() as db:
            ModelDraftStore(db,scope).stage(call,["set_rule"])
            db.execute(delete(AssistantToolRun).where(AssistantToolRun.message_id==scope.message_id))
            try:db.commit()
            except DBAPIError as error:assert error.orig.diag.constraint_name=="ck_model_source_commit";db.rollback()
            else:raise AssertionError("Database committed an orphan model draft")
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:create(scope,call),range(2)))
        assert results[0]==results[1];result=results[0];receipt=result["data"]["proposal"];identifier=uuid.UUID(receipt["proposal_id"])
        assert receipt["status"]=="pending_source" and receipt["source"]["message_id"]==str(scope.message_id)
        # Replay must bind the saved trace to the immutable proposal, even if
        # mutable conversation JSON was corrupted independently.
        with SessionLocal() as db:
            for replacement in [{"proposal_id":str(uuid.uuid4())},{"payload_sha256":"0"*64}]:
                with db.begin_nested() as savepoint:
                    forged=json.loads(json.dumps(result))
                    forged["data"]["proposal"].update(replacement)
                    db.execute(update(AssistantToolRun).where(AssistantToolRun.message_id==scope.message_id,AssistantToolRun.call_id==call.id).values(result=forged))
                    rejected({409},lambda:ModelDraftStore(db,scope).stage(call,["set_rule"]))
                    savepoint.rollback()
            db.rollback()
        with SessionLocal() as db:
            row=ProposalStore(db).owned(identifier,user,body=True)
            artifact=json.loads(ProposalStore(db).artifact(row,ProposalStore(db).clock()))
            assert artifact["source"]==source_from_row(row).model_dump(mode="json")
            assert db.scalar(select(func.count()).select_from(AssistantToolRun).where(AssistantToolRun.message_id==scope.message_id))==1
            assert db.scalar(select(func.count()).select_from(AssistantEvent).where(AssistantEvent.message_id==scope.message_id,AssistantEvent.event_type=="tool_completed"))==1
            rejected({409},lambda:ApprovalStore(db).approve(identifier,user,ApprovePreviewRequest(client_request_id=uuid.uuid4(),expected_revision_id=scope.revision_id,payload_sha256=receipt["payload_sha256"],checks_sha256=artifact["checks_sha256"],acknowledge_risks=True)))
            db.rollback()
            # Bypassing the application guard still cannot issue a pending
            # source grant. The other metadata satisfies the existing guard.
            try:
                with db.begin_nested():
                    row=ProposalStore(db).owned(identifier,user);now=ProposalStore(db).clock()
                    db.add(AssistantEditApproval(approval_id=uuid.uuid4(),client_request_id=uuid.uuid4(),owner_user_id=user,project_id=row.project_id,board_id=row.board_id,proposal_id=identifier,
                        base_revision_id=row.base_revision_id,payload_sha256=row.payload_sha256,checks_sha256=artifact["checks_sha256"],inverse_sha256=artifact["checks_sha256"],request_sha256="0"*64,
                        token_digest=secrets.token_hex(32),created_at=now,expires_at=now+timedelta(minutes=1),receipt_expires_at=row.receipt_expires_at))
                    db.flush()
            except DBAPIError as error:assert error.orig.diag.constraint_name=="ck_model_source_ready"
            else:raise AssertionError("Database issued approval for a pending source")
            try:
                with db.begin_nested():db.execute(update(AssistantEditProposal).where(AssistantEditProposal.proposal_id==identifier).values(source_model="forged"))
            except DBAPIError:pass
            else:raise AssertionError("Database allowed source rewriting")
        # Ordinary worker record delivery must not append a duplicate trace/event.
        assistant_worker.update(scope.message_id,"tool_completed",result,call=call,duration_ms=1)
        complete(scope,receipt)
        with SessionLocal() as db:
            store=ProposalStore(db);row=store.owned(identifier,user,body=True)
            assert store.summary(row,store.clock())["status"]=="draft"
            grant=ApprovalStore(db).approve(identifier,user,ApprovePreviewRequest(client_request_id=uuid.uuid4(),expected_revision_id=scope.revision_id,payload_sha256=receipt["payload_sha256"],checks_sha256=artifact["checks_sha256"],acknowledge_risks=True))
            body=CommitPreviewRequest(client_request_id=uuid.uuid4(),approval_id=uuid.UUID(grant["approval_id"]),expected_revision_id=scope.revision_id,payload_sha256=receipt["payload_sha256"],approval_token=grant["approval_token"])
            tx=ApprovalStore(db).commit(identifier,user,body)
            audit=json.loads(ApprovalStore(db).audit(uuid.UUID(tx["transaction_id"]),user)[1]);assert audit["source"]==receipt["source"]
        with SessionLocal() as db:RetentionStore(db).request_deletion(session_id,user)
        with SessionLocal() as db:RetentionStore(db).process(session_id)
        with SessionLocal() as db:
            assert db.get(AssistantMessage,scope.message_id) is None
            recovered=ApprovalStore(db).commit(identifier,user,body.model_copy(update={"approval_token":None}))
            assert recovered["transaction_id"]==tx["transaction_id"]
            assert json.loads(ApprovalStore(db).audit(uuid.UUID(tx["transaction_id"]),user)[1])["source"]==receipt["source"]
            assert ProposalStore(db).summary(ProposalStore(db).owned(identifier,user),ProposalStore(db).clock())["status"]=="committed"
        # Consent revocation remains a permanent fence even after regrant.
        revoked,revoked_session,revoked_call=fixture("consent")
        revoked_receipt=create(revoked,revoked_call)["data"]["proposal"];revoked_id=uuid.UUID(revoked_receipt["proposal_id"])
        complete(revoked,revoked_receipt)
        with SessionLocal() as db:
            store=ProposalStore(db);a=json.loads(store.artifact(store.owned(revoked_id,user,body=True),store.clock()))
            revoked_grant=ApprovalStore(db).approve(revoked_id,user,ApprovePreviewRequest(client_request_id=uuid.uuid4(),expected_revision_id=revoked.revision_id,payload_sha256=revoked_receipt["payload_sha256"],checks_sha256=a["checks_sha256"],acknowledge_risks=True))
            SessionStore(db).consent(revoked_session,user,False,None)
            SessionStore(db).consent(revoked_session,user,True,revoked.provider_binding)
            assert store.summary(store.owned(revoked_id,user),store.clock())["status"]=="source_unavailable"
            rejected({410},lambda:store.artifact(store.owned(revoked_id,user,body=True),store.clock()))
        for _ in range(20):
            with SessionLocal() as db:counts=expire_model_sources(db,2);assert counts["scanned"]<=2
            with SessionLocal() as db:
                erased=db.get(AssistantEditProposal,revoked_id).erased_at is not None
                if erased:
                    approval=db.get(AssistantEditApproval,uuid.UUID(revoked_grant["approval_id"]));assert approval.closed_reason=="revoked" and approval.token_digest is None
                    break
        else:raise AssertionError("Bounded source sweep did not erase the unavailable draft")
        uncited,_,uncited_call=fixture("uncited")
        uncited_receipt=create(uncited,uncited_call)["data"]["proposal"];complete(uncited,uncited_receipt,cite=False)
        with SessionLocal() as db:
            store=ProposalStore(db);r=store.owned(uuid.UUID(uncited_receipt["proposal_id"]),user)
            assert store.summary(r,store.clock())["status"]=="source_unavailable"
        # Exercise the same scoped asynchronous bridge used by the real worker,
        # without supplying a fake provider response or claiming inference.
        bridged,_,bridged_call=fixture("worker-bridge")
        async def check_bridge():await asyncio.to_thread(assistant_worker.control,bridged.message_id)
        bridge=ModelDraftTools(session_factory=SessionLocal,scope=bridged)
        bridged_result=asyncio.run(bridge.execute(bridged_call,["set_rule"],check=check_bridge))
        assert bridged_result.status=="ok"
        bridged_receipt=bridged_result.data["proposal"]
        assert bridged_receipt["source"]["message_id"]==str(bridged.message_id)
        assistant_worker.update(bridged.message_id,"tool_completed",packet(bridged_result),call=bridged_call,duration_ms=1)
        invalid=json.loads(json.dumps(arguments));invalid["operations"][0]["payload"]["value_nm"]=True
        invalid_call=ToolCall("invalid-"+uuid.uuid4().hex,"propose_edit",invalid)
        refused=asyncio.run(bridge.execute(invalid_call,["set_rule"],check=check_bridge))
        assert refused.status=="invalid_request" and refused.evidence==[]
        with SessionLocal() as db:
            assert db.scalar(select(func.count()).select_from(AssistantEditProposal).where(AssistantEditProposal.source_message_id==bridged.message_id))==1
            assert db.scalar(select(AssistantToolRun.tool_run_id).where(AssistantToolRun.message_id==bridged.message_id,AssistantToolRun.call_id==invalid_call.id)) is None
        complete(bridged,bridged_receipt)
        interrupted,interrupted_session,interrupted_call=fixture("bridge-cancel-after-admission")
        checkpoints=0
        async def cancel_after_admission():
            nonlocal checkpoints
            checkpoints+=1
            if checkpoints==2:
                with SessionLocal() as db:SessionStore(db).cancel(interrupted_session,user)
            await asyncio.to_thread(assistant_worker.control,interrupted.message_id)
        try:asyncio.run(ModelDraftTools(session_factory=SessionLocal,scope=interrupted).execute(interrupted_call,["set_rule"],check=cancel_after_admission))
        except TurnError as error:assert error.code=="cancelled"
        else:raise AssertionError("Cancelled bridge returned a usable draft")
        with SessionLocal() as db:
            stored=db.scalar(select(AssistantEditProposal).where(AssistantEditProposal.source_message_id==interrupted.message_id))
            assert stored is not None and ProposalStore(db).summary(stored,ProposalStore(db).clock())["status"]=="source_unavailable"
        rejected_cases=[]
        for reason in ["cancel","consent","delete","lease","expiry","request","recipient","board","actor"]:
            context,sid,tool=fixture(reason)
            with SessionLocal() as db:
                if reason=="cancel":SessionStore(db).cancel(sid,user)
                elif reason=="consent":SessionStore(db).consent(sid,user,False,None)
                elif reason=="delete":RetentionStore(db).request_deletion(sid,user)
                elif reason=="lease":
                    db.get(AssistantMessage,context.message_id).lease_expires_at=datetime.now(timezone.utc)-timedelta(seconds=1);db.flush()
                    try:
                        with db.begin_nested():db.get(AssistantMessage,context.message_id).lease_expires_at=datetime.now(timezone.utc)+timedelta(minutes=5);db.flush()
                    except DBAPIError as error:assert error.orig.diag.constraint_name=="ck_assistant_lease_renewal"
                    else:raise AssertionError("Expired turn lease was revived")
                    db.commit()
                elif reason=="request":context=context.model_copy(update={"request_sha256":"0"*64})
                elif reason=="recipient":context=context.model_copy(update={"provider_binding":"0"*64})
                elif reason=="expiry":db.get(AssistantSession,sid).expires_at=datetime.now(timezone.utc)-timedelta(seconds=1);db.commit()
                elif reason=="board":context=context.model_copy(update={"board_id":scope.board_id,"revision_id":scope.revision_id})
                else:context=context.model_copy(update={"user_id":foreign})
            rejected({403,404,409,410},lambda:create(context,tool));rejected_cases.append(reason)
        result={"verification":"passed","board_id":str(scope.board_id),"proposal_id":str(identifier),"transaction_id":tx["transaction_id"],
            "atomic_rollback_and_trace_commit_guard":True,"concurrent_once_only_admission":True,"corrupt_trace_replay_rejected":True,"source_required_for_approval":True,
            "committed_audit_and_recovery_survive_conversation_erasure":True,"consent_regrant_does_not_revive_draft":True,
            "bounded_unavailable_source_erasure_and_grant_revocation":True,"uncited_completed_source_rejected":True,"admission_rejections":rejected_cases,"inference_used":False}
        result["scoped_worker_bridge_and_invalid_intent_refusal"]=True
        result["cancellation_after_atomic_admission_fences_the_draft"]=True
        if args.browser:
            root=Path(__file__).resolve().parents[2];fixtures={}
            for label in ["pending","delayed","ready"]:
                context,sid,tool=fixture("browser "+label)
                completed=subprocess.run(["docker","compose","exec","-T","api",".venv/bin/python","tools/model_draft_runtime_qa.py"],
                    cwd=root,input=json.dumps({"scope":context.model_dump(mode="json"),"call_id":tool.id,"arguments":tool.arguments,"operations":["set_rule"]}),capture_output=True,text=True,timeout=90)
                assert completed.returncode==0,completed.stderr
                receipt=json.loads(completed.stdout)["data"]["proposal"]
                if label=="ready":complete(context,receipt)
                base=api.request(f"/boards/{context.board_id}",token=owner)
                fixtures[label]={"board_id":str(context.board_id),"session_id":str(sid),"message_id":str(context.message_id),"proposal_id":receipt["proposal_id"],"base_revision_id":base["revision_id"]}
                if label=="ready":fixtures[label]["base"]=base["board"]
            allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
            environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
            environment["PCB_E2E_MODEL_SOURCES"]=json.dumps({"email":email,"password":password,"project_id":project["project_id"],**fixtures})
            report=root/"client/test-results/model-sources-report.json";environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
            node=shutil.which("node");assert node,"Node and Chrome are required"
            run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-model-sources.spec.ts","--workers=1","--output=test-results/model-sources-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=480)
            stats=json.loads(report.read_bytes())["stats"];assert stats["expected"]==3 and stats["unexpected"]==0 and stats["skipped"]==0
            result["real_browser_source_pending_cancel_lost_delivery_and_committed_history"]=True
            result["browser_boards"]={label:value["board_id"] for label,value in fixtures.items()}
        print(json.dumps(result,indent=2))
    finally:
        with SessionLocal() as db:
            for message in db.scalars(select(AssistantMessage).where(AssistantMessage.message_id.in_(messages),AssistantMessage.status=="running")):
                message.status="cancelled";message.cancel_requested=True;message.finished_at=datetime.now(timezone.utc);message.lease_expires_at=None
            db.commit()


if __name__=="__main__":main()
