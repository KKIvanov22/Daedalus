"""Exercise proposal-bound SPICE through the local API, Docker solver and editor."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from analysis_qa import Api, create_fixture
from browser_qa import run_browser
from server.api.routers.assistant import MessageRequest
from server.assistant.dcp import AssistantResponse
from server.assistant.model_drafts import ModelDraftScope, ModelDraftStore
from server.assistant.proposal_tools import GetProposalSpiceArgs, ModelDraftTools
from server.assistant.proposal_wire import proposal_wire_contract
from server.assistant.providers import ToolCall
from server.assistant.reads import CursorCodec
from server.assistant.sessions import digest
from server.database import SessionLocal
from server.domain.board_changes import content_hash
from server.jobs import assistant_worker
from server.models import AssistantMessage, AssistantSession
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser",action="store_true")
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[2]
    api=Api()
    name="proposal_spice_"+uuid.uuid4().hex[:16]
    email,password=name+"@example.com",secrets.token_urlsafe(32)
    owner=api.request("/auth/register",{"username":name,"email":email,"display_name":"Proposal SPICE QA","password":password},expected=201)["access_token"]
    user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    foreign=api.register()

    def active_turn(f,session_id,revision_id,revision,text):
        request=MessageRequest(client_request_id=uuid.uuid4(),expected_rev=revision,text=text).model_dump(mode="json")
        message_id=uuid.uuid4();instant=datetime.now(timezone.utc)
        with SessionLocal() as db:
            session=db.get(AssistantSession,uuid.UUID(session_id))
            assert session and session.owner_user_id==user and session.board_id==uuid.UUID(f["board_id"])
            db.add(AssistantMessage(message_id=message_id,session_id=session.session_id,client_request_id=uuid.UUID(request["client_request_id"]),
                board_revision_id=uuid.UUID(revision_id),request_hash=digest(request),request=request,status="running",cancel_requested=False,
                model="verification/no_inference",usage={},reserved_tokens=0,started_at=instant,lease_expires_at=instant+timedelta(minutes=15)))
            db.commit()
            return ModelDraftScope(user_id=user,board_id=uuid.UUID(f["board_id"]),revision_id=uuid.UUID(revision_id),revision=revision,
                message_id=message_id,request_sha256=digest(request),model="verification/no_inference",provider_binding=session.provider_binding)

    def finish_turn(scope):
        assistant_worker.finish(scope.message_id,response=AssistantResponse(board_id=str(scope.board_id),rev=scope.revision,
            answer_markdown="Controlled SPICE result-read check completed; no inference ran.",certainty="insufficient_evidence",
            evidence_ids=[],highlights=[],actions=[],limitations=["No model inference or new engineering claim ran."],proposal_id=None))

    def read_spice(scope,proposal_id,pair_id,phase,*,cursor=None,limit=1,codec=None):
        reader=ModelDraftTools(session_factory=SessionLocal,scope=scope)
        args=GetProposalSpiceArgs(proposal_id=proposal_id,pair_id=pair_id,phase=phase,cursor=cursor,limit=limit)
        return reader._spice(args,"spice-read",codec,max_bytes=32000)

    def proposal(f):
        current=api.request(f"/boards/{f['board_id']}",token=owner)
        board=current["board"]
        resistor=next(row for row in board["components"] if row["id"]==f["parts"]["R1"])
        session=api.request("/assistant/sessions",{"board_id":f["board_id"],"expected_rev":current["revision"],"provider_consent":True},owner,201)
        source_scope=active_turn(f,session["session_id"],current["revision_id"],current["revision"],"Controlled proposal-SPICE source turn; no inference ran.")
        call=ToolCall("spice-proposal-"+uuid.uuid4().hex,"propose_edit",proposal_wire_contract(["move_component"]).encode({
            "rationale":"Run an actual baseline and hypothetical circuit comparison for this reviewed movement",
            "expected_benefit":"Compare the saved circuit and proposed snapshot under one explicit user model",
            "risks":["The ideal primitive models and applicability are unverified user assumptions"],
            "operations":[{"type":"move_component","payload":{"component_id":resistor["id"],"position":{"x":resistor["position"]["x"]+500000,"y":resistor["position"]["y"]+250000}}}]}))
        runner="""
import json,sys
from server.assistant.model_drafts import ModelDraftScope,ModelDraftStore
from server.assistant.providers import ToolCall
from server.database import SessionLocal
value=json.load(sys.stdin)
scope=ModelDraftScope.model_validate(value["scope"])
call=ToolCall(**value["call"])
with SessionLocal() as db:
    result=ModelDraftStore(db,scope).create(call,["move_component"])
print(json.dumps(result.data["proposal"],separators=(",",":")))
"""
        process=subprocess.run(["docker","compose","exec","-T","api",".venv/bin/python","-c",runner],cwd=root,
            input=json.dumps({"scope":source_scope.model_dump(mode="json"),"call":{"id":call.id,"name":call.name,"arguments":call.arguments}}),
            capture_output=True,text=True,timeout=60)
        if process.returncode!=0:
            assistant_worker.finish(source_scope.message_id,error="controlled_fixture_failed")
            raise RuntimeError(f"Production API runtime rejected the controlled draft fixture ({process.returncode})")
        receipt=json.loads(process.stdout)
        assistant_worker.finish(source_scope.message_id,response=AssistantResponse(board_id=str(source_scope.board_id),rev=source_scope.revision,
            answer_markdown="Controlled no-inference draft is ready for exact owner review.",certainty="insufficient_evidence",evidence_ids=[call.id],
            highlights=[],actions=[{"type":"show_proposal","proposal_id":receipt["proposal_id"]}],
            limitations=["No provider inference or engineering improvement claim ran."],proposal_id=receipt["proposal_id"]))
        receipt=api.request(f"/assistant/proposals/{receipt['proposal_id']}",token=owner)
        artifact=api.request(f"/assistant/proposals/{receipt['proposal_id']}/artifact",token=owner)
        assert artifact["proposal_id"]==receipt["proposal_id"] and artifact["preview_sha256"]==receipt["preview_sha256"]
        return current,session["session_id"],receipt,artifact

    def wait_pair(proposal_id,pair_id,*,post=False,timeout=180):
        path=f"/assistant/proposals/{proposal_id}/spice"
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            page=api.request(path,token=owner)
            pair=next(item for item in page["pairs"] if item["pair_id"]==pair_id)
            value=pair["post_commit"] if post else pair["baseline"]
            other=pair["post_commit"] if post else pair["proposed"]
            if value and other and value["status"] not in {"pending","running"} and other["status"] not in {"pending","running"}:
                return pair
            time.sleep(.5)
        raise AssertionError("Isolated SPICE solver jobs did not terminate before the verifier deadline")

    def run_native(f):
        current,session_id,receipt,artifact=proposal(f)
        assert api.request(f"/boards/{f['board_id']}",token=owner)["revision_id"]==current["revision_id"]
        path=f"/assistant/proposals/{receipt['proposal_id']}/spice"
        api.request(path,token=foreign,expected=404)
        body={"client_request_id":str(uuid.uuid4()),"expected_revision_id":receipt["base_revision_id"],"payload_sha256":receipt["payload_sha256"],
            "scenario_id":f["scenario_id"],"run":{"analysis":{"kind":"op"}}}
        pair=api.request(path,body,owner,202)
        retried=api.request(path,body,owner,202)
        assert retried["pair_id"]==pair["pair_id"] and retried["request_sha256"]==pair["request_sha256"]
        pair=wait_pair(receipt["proposal_id"],pair["pair_id"])
        assert pair["preview_status"]=="completed",(pair["baseline"]["status"],pair["proposed"]["status"])
        assert pair["preview_evidence"] and pair["preview_result_sha256"]==content_hash(pair["preview_evidence"])
        evidence=pair["preview_evidence"]
        assert evidence["phase"]=="preview" and evidence["payload_sha256"]==receipt["payload_sha256"]
        assert evidence["base_sha256"]==receipt["base_sha256"] and evidence["preview_sha256"]==receipt["preview_sha256"]
        assert pair["baseline"]["target_revision_id"]==receipt["base_revision_id"] and pair["proposed"]["target_revision_id"] is None
        assert pair["baseline"]["target_snapshot_sha256"]==receipt["base_sha256"] and pair["proposed"]["target_snapshot_sha256"]==receipt["preview_sha256"]
        assert pair["baseline"]["input_sha256"]!=pair["proposed"]["input_sha256"]
        assert pair["baseline"]["artifact_sha256"] and pair["proposed"]["artifact_sha256"]
        assert pair["baseline"]["summary"]["signals"] and pair["proposed"]["summary"]["signals"]

        read_scope=active_turn(f,session_id,current["revision_id"],current["revision"],"Read the exact paired solver evidence; no new inference requested.")
        cursor_codec=CursorCodec(secrets.token_urlsafe(32))
        baseline_read=read_spice(read_scope,receipt["proposal_id"],pair["pair_id"],"baseline",limit=1,codec=cursor_codec)
        assert baseline_read.status=="partial" and baseline_read.data["schema"]=="proposal_spice_read/1"
        assert baseline_read.data["target_snapshot_sha256"]==receipt["base_sha256"]
        assert len(baseline_read.data["summary"]["signals"])==1 and baseline_read.data["next_cursor"]
        try:read_spice(read_scope,receipt["proposal_id"],pair["pair_id"],"proposed",cursor=baseline_read.data["next_cursor"],codec=cursor_codec)
        except HTTPException as error:assert error.status_code==422
        else:raise AssertionError("A phase-bound SPICE cursor was accepted for another snapshot")
        baseline_tail=read_spice(read_scope,receipt["proposal_id"],pair["pair_id"],"baseline",cursor=baseline_read.data["next_cursor"],codec=cursor_codec)
        assert baseline_tail.data["offset"]==1 and baseline_tail.data["phase"]=="baseline"
        proposed_read=read_spice(read_scope,receipt["proposal_id"],pair["pair_id"],"proposed",limit=8,codec=cursor_codec)
        assert proposed_read.status=="ok" and proposed_read.data["target_snapshot_sha256"]==receipt["preview_sha256"]

        other_session=api.request("/assistant/sessions",{"board_id":f["board_id"],"expected_rev":current["revision"],"provider_consent":True},owner,201)
        foreign_scope=active_turn(f,other_session["session_id"],current["revision_id"],current["revision"],"Attempt an out-of-session SPICE read; no inference requested.")
        try:read_spice(foreign_scope,receipt["proposal_id"],pair["pair_id"],"baseline",codec=cursor_codec)
        except HTTPException as error:assert error.status_code==404
        else:raise AssertionError("A proposal SPICE read escaped its source assistant session")
        finish_turn(foreign_scope);finish_turn(read_scope)

        base=pair["baseline"];axis=base["summary"]["axis"];signal=base["summary"]["signals"][0]
        wave=api.request(f"/assistant/analyses/{base['job_id']}/window",{"signal_id":signal["signal_id"],"start":axis["start"],"stop":axis["stop"],"max_points":4,"representation":"real"},owner,200)
        assert wave["job_id"]==base["job_id"] and wave["signal_id"]==signal["signal_id"] and wave["samples_in_window"]>=1
        _,compressed,headers=api.request(f"/assistant/analyses/{base['job_id']}/artifact",token=owner,binary=True,with_headers=True)
        assert compressed and headers.get("content-type","").startswith("application/gzip")
        api.request(f"/assistant/analyses/{base['job_id']}/window",{"signal_id":signal["signal_id"],"start":axis["start"],"stop":axis["stop"],"max_points":4},foreign,expected=404)

        approval=f"/assistant/proposals/{receipt['proposal_id']}/approve"
        approve={"client_request_id":str(uuid.uuid4()),"expected_revision_id":receipt["base_revision_id"],"payload_sha256":receipt["payload_sha256"],"checks_sha256":artifact["checks_sha256"],"acknowledge_risks":True}
        api.request(approval,approve,owner,expected=409)
        api.request(approval,{**approve,"spice_acknowledgements":["0"*64]},owner,expected=409)
        approval_status,approval_result=api.request(approval,{**approve,"spice_acknowledgements":[pair["preview_result_sha256"]]},owner,(201,409),with_status=True)
        if approval_status!=201:
            detail=approval_result.get("detail",{}) if isinstance(approval_result,dict) else {}
            code=detail.get("code","approval_refused") if isinstance(detail,dict) else str(detail)
            raise AssertionError(f"Exact SPICE acknowledgement was refused: {code}")
        grant=approval_result
        assert grant["spice_acknowledgements"]==[pair["preview_result_sha256"]]
        commit={"client_request_id":str(uuid.uuid4()),"approval_id":grant["approval_id"],"expected_revision_id":receipt["base_revision_id"],
            "payload_sha256":receipt["payload_sha256"],"approval_token":grant["approval_token"]}
        transaction=api.request(f"/assistant/proposals/{receipt['proposal_id']}/commit",commit,owner,201)
        committed_preview={**artifact["preview"],"revision":transaction["committed_revision"]}
        assert content_hash(committed_preview)==transaction["committed_sha256"]
        saved=api.request(f"/boards/{f['board_id']}",token=owner)
        assert saved["revision_id"]==transaction["committed_revision_id"]
        assert content_hash(saved["board"])==transaction["committed_sha256"]
        api.request(f"/assistant/transactions/{transaction['transaction_id']}/spice",token=foreign,expected=404)
        # Exercise the real retention path while the independent saved-revision
        # solver is still queued whenever Docker has not claimed it yet.
        api.request(f"/assistant/proposals/{receipt['proposal_id']}/dismiss",{"payload_sha256":receipt["payload_sha256"]},owner,200)

        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            page=api.request(f"/assistant/transactions/{transaction['transaction_id']}/spice",token=owner)
            assert page["proposal_id"]==receipt["proposal_id"] and page["payload_sha256"]==receipt["payload_sha256"] and len(page["pairs"])==1
            committed_pair=page["pairs"][0]
            if committed_pair["post_commit"] and committed_pair["post_commit"]["status"] not in {"pending","running"}:
                break
            time.sleep(.5)
        else:raise AssertionError("Independent saved-revision SPICE solver did not terminate")
        assert committed_pair["post_commit"]["status"]=="completed",committed_pair["post_commit"]["status"]
        assert committed_pair["post_result_sha256"]==content_hash(committed_pair["post_commit_evidence"])
        assert committed_pair["post_commit"]["target_revision_id"]==transaction["committed_revision_id"]
        assert committed_pair["post_commit"]["target_snapshot_sha256"]==transaction["committed_sha256"]
        assert committed_pair["post_commit_evidence"]["approved_comparison_sha256"]==pair["preview_result_sha256"]
        audit=api.request(f"/assistant/transactions/{transaction['transaction_id']}/audit",token=owner,binary=True)
        audit_json=json.loads(audit)
        assert hashlib.sha256(audit).hexdigest()==transaction["audit_sha256"]
        assert audit_json["spice_acknowledgements"]==[pair["preview_result_sha256"]]
        assert audit_json["proposal_spice_comparisons"]==[evidence]
        assert api.request(f"/assistant/proposals/{receipt['proposal_id']}/artifact",token=owner,expected=410)
        assert api.request(f"/assistant/transactions/{transaction['transaction_id']}/spice",token=owner)["pairs"][0]["post_result_sha256"]==committed_pair["post_result_sha256"]
        committed_scope=active_turn(f,session_id,transaction["committed_revision_id"],transaction["committed_revision"],
            "Read the exact saved-revision solver evidence; no new inference requested.")
        committed_read=read_spice(committed_scope,receipt["proposal_id"],pair["pair_id"],"post_commit",limit=8,codec=cursor_codec)
        assert committed_read.status=="ok" and committed_read.data["target_revision_id"]==transaction["committed_revision_id"]
        assert committed_read.data["target_snapshot_sha256"]==transaction["committed_sha256"]
        assert committed_read.data["result_sha256"]==committed_pair["post_result_sha256"]
        finish_turn(committed_scope)
        return {"board_id":f["board_id"],"proposal_id":receipt["proposal_id"],"transaction_id":transaction["transaction_id"],
            "pair_id":pair["pair_id"],"baseline_job_id":pair["baseline"]["job_id"],"proposed_job_id":pair["proposed"]["job_id"],
            "post_commit_job_id":committed_pair["post_commit"]["job_id"],"preview_result_sha256":pair["preview_result_sha256"],
            "post_result_sha256":committed_pair["post_result_sha256"]}

    def run_pair_cancellation():
        f=create_fixture(api,owner)
        _,_,receipt,_=proposal(f)
        body={"client_request_id":str(uuid.uuid4()),"expected_revision_id":receipt["base_revision_id"],"payload_sha256":receipt["payload_sha256"],
            "scenario_id":f["scenario_id"],"run":{"analysis":{"kind":"op"}}}
        container=subprocess.run(["docker","compose","ps","-q","analysis-worker"],cwd=root,capture_output=True,text=True,timeout=30,check=True).stdout.strip()
        if not container:raise AssertionError("The real analysis worker is required for paired cancellation verification")
        paused=subprocess.run(["docker","inspect","--format","{{.State.Paused}}",container],capture_output=True,text=True,timeout=30,check=True).stdout.strip().lower()=="true"
        if not paused:subprocess.run(["docker","compose","pause","analysis-worker"],cwd=root,capture_output=True,text=True,timeout=30,check=True)
        try:
            path=f"/assistant/proposals/{receipt['proposal_id']}/spice"
            pair=api.request(path,body,owner,202)
            cancel_path=f"{path}/{pair['pair_id']}/cancel"
            api.request(cancel_path,token=foreign,expected=404,method="POST")
            cancelled=api.request(cancel_path,token=owner,expected=200,method="POST")
            assert cancelled["preview_status"]=="cancelled"
            assert cancelled["baseline"]["status"]==cancelled["proposed"]["status"]=="cancelled"
            assert cancelled["preview_evidence"] and cancelled["preview_result_sha256"]==content_hash(cancelled["preview_evidence"])
            assert cancelled["baseline"]["artifact_sha256"] is None and cancelled["proposed"]["artifact_sha256"] is None
            retried=api.request(cancel_path,token=owner,expected=200,method="POST")
            assert retried["pair_id"]==pair["pair_id"] and retried["preview_result_sha256"]==cancelled["preview_result_sha256"]
            return {"board_id":f["board_id"],"proposal_id":receipt["proposal_id"],"pair_id":pair["pair_id"],
                "preview_result_sha256":cancelled["preview_result_sha256"],"both_queued_jobs_cancelled_without_artifacts":True}
        finally:
            if not paused:subprocess.run(["docker","compose","unpause","analysis-worker"],cwd=root,capture_output=True,text=True,timeout=30,check=True)

    native=run_native(create_fixture(api,owner))
    cancellation=run_pair_cancellation()
    result={"verification":"passed","actual_docker_baseline_proposed_and_post_commit_solves":True,"snapshot_input_and_runtime_evidence_bound":True,
        "actual_bounded_waveform_and_private_artifact_read":True,"exact_acknowledgement_and_immutable_audit":True,
        "transaction_history_survives_preview_erasure":True,"post_commit_run_survives_preview_erasure":True,
        "same_session_model_reads_have_exact_phase_signed_pagination_and_cross_session_refusal":True,
        "real_owned_pair_cancellation_and_no_artifacts":cancellation,"inference_used":False,"native":native}

    if args.browser:
        f=create_fixture(api,owner)
        current,session_id,receipt,artifact=proposal(f)
        fixture={"email":email,"password":password,"project_id":f["project_id"],"board_id":f["board_id"],"proposal_id":receipt["proposal_id"],
            "scenario_id":f["scenario_id"],"base_revision":current["revision"],"revision_id":current["revision_id"],"payload_sha256":receipt["payload_sha256"],
            "preview":artifact["preview"]}
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
        environment["PCB_E2E_PROPOSAL_SPICE"]=json.dumps(fixture)
        report=root/"client/test-results/proposal-spice-report.json"
        environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
        node=shutil.which("node")
        assert node,"Node and the production browser runtime are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-proposal-spice.spec.ts","--workers=1","--output=test-results/proposal-spice-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=600)
        stats=json.loads(report.read_bytes())["stats"]
        assert stats["expected"]==1 and stats["unexpected"]==0 and stats["skipped"]==0,stats
        result["real_editor_run_review_acknowledgement_commit_and_saved_revision_rerun"]=True
        result["browser_board_id"]=f["board_id"]

    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
