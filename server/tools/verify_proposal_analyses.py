"""Actual saved assumptions, preview/approval guards, child checks and browser UI.

Uses isolated local QA accounts and public canonical services. Controlled model
records explicitly say verification/no_inference; no provider output is supplied.
"""
import argparse
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import time
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError

from analysis_qa import Api, create_fixture
from browser_qa import run_browser
from server.api.routers.assistant import MessageRequest
from server.assistant.dcp import AssistantResponse, packet
from server.assistant.proposal_artifacts import request_hash
from server.assistant.proposal_analysis_contracts import PreviewAnalysis, seal_analysis
from server.assistant.proposal_operations import CreateProposalRequest
from server.assistant.model_drafts import ModelDraftScope
from server.assistant.proposal_tools import GetProposalAnalysisArgs, ModelDraftTools
from server.assistant.proposal_wire import proposal_wire_contract
from server.assistant.reads import CursorCodec
from server.assistant.sessions import digest
from server.core.config import settings
from server.database import SessionLocal
from server.domain.board import LayerKind
from server.domain.board_changes import canonical_json, content_hash
from server.jobs import assistant_worker
from server.models import AssistantEditApproval, AssistantEditProposal, AssistantMessage, AssistantSession
from server.assistant.providers import ToolCall


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--browser",action="store_true");args=parser.parse_args()
    root=Path(__file__).resolve().parents[2];api=Api();name="bound_analysis_"+uuid.uuid4().hex[:16]
    email,password=name+"@example.com",secrets.token_urlsafe(32)
    owner=api.request("/auth/register",{"username":name,"email":email,"display_name":"Bound analysis QA","password":password},expected=201)["access_token"]
    user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"]);foreign=api.register();messages=[]
    def fixture():
        f=create_fixture(api,owner);base=api.request(f"/boards/{f['board_id']}",token=owner)
        layer=next(row for row in base["board"]["layers"] if row["kind"]==LayerKind.COPPER_SIGNAL.value and row["enabled"])
        tid=str(uuid.uuid4());width=max(base["board"]["constraints"]["min_trace_width_nm"],250001)
        api.request(f"/boards/{f['board_id']}/commits",{"base_revision_id":base["revision_id"],"client_commit_id":str(uuid.uuid4()),"operations":[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"add_track_segment","payload":{"track_id":tid,"net_id":f["nets"]["IN"],"layer_id":layer["id"],"width_nm":width,"start":{"x":10000001,"y":20000003},"end":{"x":20000005,"y":30000007}}}]},owner,201)
        base=api.request(f"/boards/{f['board_id']}",token=owner);r=f["parts"]["R1"]
        source=api.request(f"/assistant/boards/{f['board_id']}/scenarios",{"expected_rev":base["revision"],"inputs":{"name":"Явни условия · Ω","description":"Synthetic operating hypotheses; no measured or verified ratings", "components":[{"component_id":r,"power":{"model":"specified_dissipation","power_w":4},"thermal":{"ambient_c":20,"theta_ja_c_per_w":10,"junction_threshold_c":55,"conditions":"Explicit unchanged assumed board and airflow"},"source_note":"Synthetic fixed dissipation, not inferred from the part value"}],"traces":[{"trace_id":tid,"current_a":-2,"resistivity_ohm_m":1.724e-8,"conductor_temperature_c":20,"source_note":"Synthetic explicit conductor material/current"}]}},owner,201)
        component=next(row for row in base["board"]["components"] if row["id"]==r);trace=next(row for row in base["board"]["traces"] if row["id"]==tid)
        operations=[{"type":"move_component","payload":{"component_id":r,"position":{"x":component["position"]["x"]+12345,"y":component["position"]["y"]+6789}}},
            {"type":"delete_track","payload":{"track_id":tid}}, {"type":"restore_track","payload":{"track_id":tid,"net_id":trace["net_id"],"layer_id":trace["layer_id"],"width_nm":width*2,"segments":trace["segments"]}}]
        requests=[{"analysis":"thermal","scenario_id":source["scenario_id"],"target_ids":[r]}, {"analysis":"power","scenario_id":source["scenario_id"],"target_ids":[r,f["parts"]["C1"]]}, {"analysis":"trace","scenario_id":source["scenario_id"],"target_ids":[tid]}]
        intent={"rationale":"Review exact movement and conductor width under saved assumptions","expected_benefit":"Test the calculated conductor change; no thermal improvement inferred","risks":["Scenario applicability after geometry changes is unverified","One requested component has no operating point","SPICE and spatial/transient thermal solvers are not requested"],"operations":operations,"analysis_requests":requests}
        return f,base,source,intent
    def wait(transaction):
        deadline=time.monotonic()+100
        while time.monotonic()<deadline:
            value=api.request(f"/assistant/transactions/{transaction['transaction_id']}",token=owner)
            if value["post_checks"]["status"]=="completed":return api.request(f"/assistant/transactions/{transaction['transaction_id']}/post-checks",token=owner)
            assert value["post_checks"]["status"]!="failed",value["post_checks"]["error_code"]
            time.sleep(.5)
        raise AssertionError("Requested post-commit calculations did not complete")
    def running(f,base):
        session=api.request("/assistant/sessions",{"board_id":f["board_id"],"expected_rev":base["revision"],"provider_consent":True},owner,201)
        request=MessageRequest(client_request_id=uuid.uuid4(),expected_rev=base["revision"],text="Controlled requested-analysis fixture; no inference requested").model_dump(mode="json");mid=uuid.uuid4()
        with SessionLocal() as db:
            saved=db.get(AssistantSession,uuid.UUID(session["session_id"]))
            db.add(AssistantMessage(message_id=mid,session_id=saved.session_id,client_request_id=uuid.UUID(request["client_request_id"]),board_revision_id=uuid.UUID(base["revision_id"]),request_hash=digest(request),request=request,status="running",cancel_requested=False,model="verification/no_inference",usage={},reserved_tokens=0,started_at=datetime.now(timezone.utc),lease_expires_at=datetime.now(timezone.utc)+timedelta(minutes=15)));db.commit()
            scope=ModelDraftScope(user_id=user,board_id=f["board_id"],revision_id=base["revision_id"],revision=base["revision"],message_id=mid,request_sha256=digest(request),model="verification/no_inference",provider_binding=saved.provider_binding)
        messages.append(mid);return scope,session["session_id"]
    try:
        f,base,source,intent=fixture();path=f"/assistant/boards/{f['board_id']}/proposals"
        request={**intent,"client_request_id":str(uuid.uuid4()),"expected_revision_id":base["revision_id"]}
        receipt=api.request(path,request,owner,201);pid=receipt["proposal_id"];detail=f"/assistant/proposals/{pid}"
        artifact=api.request(detail+"/artifact",token=owner);bound=[PreviewAnalysis.model_validate(value) for value in artifact["checks"]["bound_analyses"]]
        assert len(bound)==3 and bound[0].baseline.results[0].component.junction_estimate_c==60 and bound[0].proposed.results[0].component.junction_estimate_c==60
        assert bound[0].proposed.results[0].component.scenario_threshold_status=="exceeded" and bound[0].changed_fields
        assert not bound[1].proposed.complete and bound[1].proposed.results[1].status=="insufficient_inputs"
        assert abs(bound[2].proposed.results[0].trace.resistance_ohm/bound[2].baseline.results[0].trace.resistance_ohm-.5)<1e-12
        assert bound[2].proposed.results[0].trace.voltage_drop_v<0
        assert api.request(f"/boards/{f['board_id']}",token=owner)["revision_id"]==base["revision_id"]
        api.request(detail+"/artifact",token=foreign,expected=404)
        approve={"client_request_id":str(uuid.uuid4()),"expected_revision_id":base["revision_id"],"payload_sha256":receipt["payload_sha256"],"checks_sha256":artifact["checks_sha256"],"acknowledge_risks":True}
        api.request(detail+"/approve",approve,owner,409)
        api.request(detail+"/approve",{**approve,"analysis_acknowledgements":["0"*64]*3},owner,409)
        with SessionLocal() as db:
            row=db.get(AssistantEditProposal,uuid.UUID(pid));now=db.scalar(select(func.clock_timestamp()))
            try:
                with db.begin_nested():
                    db.add(AssistantEditApproval(approval_id=uuid.uuid4(),client_request_id=uuid.uuid4(),owner_user_id=user,project_id=row.project_id,board_id=row.board_id,proposal_id=row.proposal_id,base_revision_id=row.base_revision_id,payload_sha256=row.payload_sha256,checks_sha256=artifact["checks_sha256"],inverse_sha256="0"*64,request_sha256="0"*64,token_digest=secrets.token_hex(32),analysis_acknowledgements=[],created_at=now,expires_at=now+timedelta(minutes=1),receipt_expires_at=row.receipt_expires_at));db.flush()
            except DBAPIError as error:assert error.orig.diag.constraint_name=="ck_edit_analysis_acknowledgements"
            else:raise AssertionError("Database issued a grant with missing calculation acknowledgements")
        # Retain a coherent immutable QA artifact with a different calculation
        # engine identity. Recomputed checks must refuse it even when all JSON,
        # metadata and per-analysis hashes agree internally.
        forged=deepcopy(artifact);bad_id,bad_request=uuid.uuid4(),uuid.uuid4()
        item=deepcopy(forged["checks"]["bound_analyses"][0]);item.pop("evidence_sha256")
        item["baseline"]["engine_sha256"]=item["proposed"]["engine_sha256"]="0"*64
        forged["checks"]["bound_analyses"][0]=seal_analysis(**item).model_dump(mode="json")
        forged["proposal_id"]=str(bad_id);forged["checks_sha256"]=content_hash(forged["checks"])
        new_request=CreateProposalRequest.model_validate({**intent,"client_request_id":bad_request,"expected_revision_id":base["revision_id"]})
        forged["request_sha256"]=request_hash(new_request,project_id=uuid.UUID(f["project_id"]),board_id=uuid.UUID(f["board_id"]))
        text=canonical_json(forged);bad_hash=hashlib.sha256(text.encode()).hexdigest()
        with SessionLocal() as db:
            original=db.get(AssistantEditProposal,uuid.UUID(pid))
            copied={column.name:getattr(original,column.name) for column in AssistantEditProposal.__table__.columns}
            copied.update(proposal_id=bad_id,client_request_id=bad_request,request_sha256=forged["request_sha256"],payload_json=text,payload_bytes=len(text.encode()),payload_sha256=bad_hash)
            db.add(AssistantEditProposal(**copied));db.commit()
        api.request(f"/assistant/proposals/{bad_id}/approve",{**approve,"payload_sha256":bad_hash,"checks_sha256":forged["checks_sha256"],"analysis_acknowledgements":[value["evidence_sha256"] for value in forged["checks"]["bound_analyses"]]},owner,409)
        api.request(f"/assistant/proposals/{bad_id}/dismiss",{"payload_sha256":bad_hash},owner)
        acks=[value.evidence_sha256 for value in bound]
        grant=api.request(detail+"/approve",{**approve,"analysis_acknowledgements":acks},owner,201)
        with SessionLocal() as db:
            try:
                with db.begin_nested():db.execute(update(AssistantEditApproval).where(AssistantEditApproval.approval_id==uuid.UUID(grant["approval_id"])).values(closed_at=db.scalar(select(func.clock_timestamp())),closed_reason="revoked",token_digest=None,analysis_acknowledgements=[]))
            except DBAPIError:pass
            else:raise AssertionError("Database rewrote acknowledged evidence during closure")
        commit={"client_request_id":str(uuid.uuid4()),"approval_id":grant["approval_id"],"expected_revision_id":base["revision_id"],"payload_sha256":receipt["payload_sha256"],"approval_token":grant["approval_token"]}
        completed=subprocess.run(["docker","compose","exec","-T","api",".venv/bin/python","tools/proposal_analysis_runtime_qa.py"],cwd=root,input=json.dumps({"owner_id":str(user),"proposal_id":pid,"commit":commit}),capture_output=True,text=True,timeout=90)
        assert completed.returncode==0,completed.stderr
        assert json.loads(completed.stdout)["verification"]=="passed"
        transaction=api.request(detail+"/commit",commit,owner,201);actual=wait(transaction)
        assert len(actual["bound_analyses"])==3 and actual["bound_analyses"][0]["evaluation"]["results"][0]["component"]["junction_estimate_c"]==60
        assert all(value["evaluation"]["board_sha256"]==transaction["committed_sha256"] for value in actual["bound_analyses"])
        assert not actual["bound_analyses"][1]["evaluation"]["complete"]
        audit=api.request(f"/assistant/transactions/{transaction['transaction_id']}/audit",token=owner,binary=True)
        assert hashlib.sha256(audit).hexdigest()==transaction["audit_sha256"] and json.loads(audit)["analysis_acknowledgements"]==acks
        current=api.request(f"/boards/{f['board_id']}",token=owner)
        historical=deepcopy(request);historical["operations"][0]["payload"]["position"]["x"]+=1
        api.request(path,{**historical,"client_request_id":str(uuid.uuid4()),"expected_revision_id":current["revision_id"]},owner,404)
        result={"verification":"passed","board_id":f["board_id"],"proposal_id":pid,"transaction_id":transaction["transaction_id"],"paired_actual_estimates_and_missing_inputs":True,"no_inferred_thermal_improvement":True,"exact_conductor_geometry_and_signed_current":True,"explicit_acknowledgements_and_database_guards":True,"recomputed_analysis_engine_mismatch_refused":True,"actual_audit_fault_rollback":True,"fresh_saved_revision_child_results":True,"cross_revision_source_reuse_refused":True,"inference_used":False}
        if args.browser:
            f,base,source,intent=fixture();scope,sid=running(f,base);call_id="bound-"+uuid.uuid4().hex
            names=list(dict.fromkeys(value["type"] for value in intent["operations"]));arguments=proposal_wire_contract(names).encode(intent)
            completed=subprocess.run(["docker","compose","exec","-T","api",".venv/bin/python","tools/model_draft_runtime_qa.py"],cwd=root,input=json.dumps({"scope":scope.model_dump(mode="json"),"call_id":call_id,"arguments":arguments,"operations":names}),capture_output=True,text=True,timeout=90)
            assert completed.returncode==0,completed.stderr
            receipt=json.loads(completed.stdout)["data"]["proposal"]
            bridge=ModelDraftTools(session_factory=SessionLocal,scope=scope);codec=CursorCodec(settings.jwt_secret_key)
            async def check():await asyncio.to_thread(assistant_worker.control,scope.message_id)
            first=asyncio.run(bridge.analysis(GetProposalAnalysisArgs(proposal_id=receipt["proposal_id"],analysis_index=1,phase="proposed",limit=1),call_id="analysis-first",check=check,cursors=codec,max_bytes=32000))
            assert first.status=="partial" and not first.data["page_complete"] and not first.data["analysis_complete"]
            second=asyncio.run(bridge.analysis(GetProposalAnalysisArgs(proposal_id=receipt["proposal_id"],analysis_index=1,phase="proposed",limit=1,cursor=first.data["next_cursor"]),call_id="analysis-second",check=check,cursors=codec,max_bytes=32000))
            assert second.status=="partial" and second.data["page_complete"] and second.data["results"][0]["status"]=="insufficient_inputs"
            invalid=asyncio.run(bridge.analysis(GetProposalAnalysisArgs(proposal_id=receipt["proposal_id"],analysis_index=1,phase="baseline",limit=1,cursor=first.data["next_cursor"]),call_id="analysis-wrong-phase",check=check,cursors=codec,max_bytes=32000))
            assert invalid.status=="invalid_request" and invalid.evidence==[]
            other=ModelDraftTools(session_factory=SessionLocal,scope=scope.model_copy(update={"message_id":uuid.uuid4()}))
            denied=asyncio.run(other.analysis(GetProposalAnalysisArgs(proposal_id=receipt["proposal_id"],analysis_index=1,phase="proposed"),call_id="analysis-other-turn",check=check,cursors=codec,max_bytes=32000))
            assert denied.status=="invalid_request" and denied.data["http_status"]==404 and denied.evidence==[]
            bounded=asyncio.run(bridge.analysis(GetProposalAnalysisArgs(proposal_id=receipt["proposal_id"],analysis_index=1,phase="proposed"),call_id="analysis-too-small",check=check,cursors=codec,max_bytes=100))
            assert bounded.status=="invalid_request" and bounded.data["http_status"]==413 and bounded.evidence==[]
            for call,value in [("analysis-first",first),("analysis-second",second)]:
                body={"proposal_id":receipt["proposal_id"],"analysis_index":1,"phase":"proposed","limit":1,"cursor":None if call=="analysis-first" else first.data["next_cursor"]}
                assistant_worker.update(scope.message_id,"tool_completed",packet(value),call=ToolCall(call,"get_proposal_analysis",body),duration_ms=1)
            assistant_worker.finish(scope.message_id,response=AssistantResponse(board_id=f["board_id"],rev=base["revision"],answer_markdown="Controlled requested-calculation draft is ready for explicit review. No inference was performed.",certainty="insufficient_evidence",evidence_ids=[call_id,"analysis-first","analysis-second"],highlights=[],actions=[],limitations=["User assumptions remain unverified; no model inference ran"],proposal_id=receipt["proposal_id"]))
            fixture_data={"email":email,"password":password,"project_id":f["project_id"],"board_id":f["board_id"],"session_id":sid,"message_id":str(scope.message_id),"proposal_id":receipt["proposal_id"],"scenario_id":source["scenario_id"],"base_revision":base["revision"],"r_id":f["parts"]["R1"],"trace_id":intent["analysis_requests"][2]["target_ids"][0]}
            allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"};environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
            environment["PCB_E2E_PROPOSAL_ANALYSES"]=json.dumps(fixture_data);report=root/"client/test-results/proposal-analyses-report.json";environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
            node=shutil.which("node");assert node,"Node and Chrome are required"
            run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-proposal-analyses.spec.ts","--workers=1","--output=test-results/proposal-analyses-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=600)
            stats=json.loads(report.read_bytes())["stats"];assert stats["expected"]==1 and stats["unexpected"]==0 and stats["skipped"]==0
            result.update(real_browser_estimate_review_explicit_ack_commit_reuse_and_undo=True,browser_board_id=f["board_id"],actual_model_analysis_pages_and_scope_cursors=True)
        print(json.dumps(result,indent=2))
    finally:
        with SessionLocal() as db:
            for message in db.scalars(select(AssistantMessage).where(AssistantMessage.message_id.in_(messages),AssistantMessage.status=="running")):
                message.status="cancelled";message.cancel_requested=True;message.finished_at=datetime.now(timezone.utc);message.lease_expires_at=None
            db.commit()


if __name__=="__main__":main()
