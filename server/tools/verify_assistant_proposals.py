"""Real configured-provider draft acceptance through API, worker and browser.

Creates only local QA accounts and boards. Does not inject tool results, alter
model configuration, raise budgets, or mark a provider failure as a passed gate.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import time
import uuid

from analysis_qa import Api
from browser_qa import run_browser
from server.core.config import settings
from server.assistant.proposal_sources import source_from_row
from server.database import SessionLocal
from server.domain.board import Net
from server.domain.serialization import to_payload
from server.models import AssistantEditProposal, AssistantMessage, AssistantToolRun
from sqlalchemy import select


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",choices=["single","mixed","both"],default="both")
    parser.add_argument("--browser",action="store_true")
    args=parser.parse_args();api=Api();name="provider_drafts_"+uuid.uuid4().hex[:16]
    email,password=name+"@example.com",secrets.token_urlsafe(32)
    owner=api.request("/auth/register",{"username":name,"email":email,"display_name":"Provider draft QA","password":password},expected=201)["access_token"]
    capabilities=api.request("/assistant/capabilities",token=owner)
    if not capabilities["ready"]:raise RuntimeError(capabilities["error_code"])
    project=api.request("/projects",{"name":"Configured-provider draft acceptance"},owner,201)
    fixtures=[];report={"verification":"running","provider":capabilities["provider"],"model":capabilities["model"],"cases":[]}
    for kind in (["single","mixed"] if args.case=="both" else [args.case]):
        saved=api.request(f"/projects/{project['project_id']}/boards",{"name":kind+" provider draft","width_nm":40_000_000,"height_nm":30_000_000},owner,201)
        target=saved["board"]["constraints"]["min_clearance_nm"]+12345
        new_net=str(uuid.uuid4());net_name="PROVIDER_QA_"+uuid.uuid4().hex[:8]
        instruction=f"Prepare one unapproved draft changing only min_clearance_nm to exactly {target} integer nanometres."
        if kind=="mixed":instruction+=f" In that same atomic draft also create one net named {net_name} with new proposed UUID {new_net} and no net class."
        instruction+=" Inspect the exact saved canonical constraints first. Use the edits toolset, select only the required operation kinds and call propose_edit. Finish with its actual proposal ID and cited successful call ID. These are explicit QA inputs, not engineering recommendations. Do not approve, commit, undo or claim operating analyses ran."
        session=api.request("/assistant/sessions",{"board_id":saved["board_id"],"expected_rev":1,"provider_consent":True},owner,201)
        path=f"/assistant/sessions/{session['session_id']}"
        message=api.request(path+"/messages",{"client_request_id":str(uuid.uuid4()),"expected_rev":1,"text":instruction},owner,202)
        entry={"case":kind,"board_id":saved["board_id"],"session_id":session["session_id"],"message_id":message["message_id"]};report["cases"].append(entry)
        deadline=time.monotonic()+settings.assistant_turn_seconds+45
        try:
            while time.monotonic()<deadline:
                history=api.request(path,token=owner)
                turn=next(item for item in history["messages"] if item["message_id"]==message["message_id"])
                if turn["status"] not in {"pending","running"}:break
                time.sleep(1)
            else:raise RuntimeError("worker_verification_deadline")
            if turn["status"]!="completed":raise RuntimeError(turn["error_code"] or turn["status"])
            runs=api.request(path+f"/messages/{message['message_id']}/evidence",token=owner)["runs"]
            successful=[row for row in runs if row["tool"]=="propose_edit" and row["result"]["status"]=="ok"]
            assert len(successful)==1,"Expected one atomic model draft"
            run=successful[0];receipt=run["result"]["data"]["proposal"];identifier=receipt["proposal_id"]
            response=turn["response"]
            assert run["call_id"] in response["evidence_ids"]
            assert response["proposal_id"]==identifier or any(action.get("type")=="show_proposal" and action.get("proposal_id")==identifier for action in response["actions"])
            assert {"get_edit_target","select_edit_operations","propose_edit"}<={row["tool"] for row in runs if row["result"]["status"]=="ok"}
            actual=api.request(f"/assistant/proposals/{identifier}",token=owner)
            assert actual["status"]=="draft" and actual["payload_sha256"]==receipt["payload_sha256"]
            raw=api.request(f"/assistant/proposals/{identifier}/artifact",token=owner,binary=True)
            assert hashlib.sha256(raw).hexdigest()==actual["payload_sha256"]
            artifact=json.loads(raw);expected=deepcopy(saved["board"]);expected["constraints"]["min_clearance_nm"]=target
            if kind=="mixed":expected["nets"].append(to_payload(Net(uuid.UUID(new_net),net_name)))
            assert artifact["preview"]==expected,"Model proposed changes outside the exact requested intent"
            assert api.request(f"/boards/{saved['board_id']}",token=owner)["revision_id"]==saved["revision_id"],"Draft creation mutated the board"
            with SessionLocal() as db:
                row=db.get(AssistantEditProposal,uuid.UUID(identifier));source=source_from_row(row)
                stored_message=db.get(AssistantMessage,uuid.UUID(message["message_id"]))
                trace=db.scalar(select(AssistantToolRun).where(AssistantToolRun.message_id==stored_message.message_id,AssistantToolRun.call_id==run["call_id"]))
                assert source.message_id==stored_message.message_id and source.request_sha256==stored_message.request_hash and source.model==stored_message.model
                assert source.arguments_sha256==trace.arguments_digest and artifact["source"]==source.model_dump(mode="json")
            assert 0<turn["usage"]["total_tokens"]<=settings.assistant_max_total_tokens
            entry.update(status="passed",proposal_id=identifier,tools=[row["tool"] for row in runs],usage=turn["usage"])
            fixtures.append({**entry,"model_origin":actual["source"]["model"]})
        except Exception as error:
            api.request(path+"/cancel",{},owner)
            report.update(verification="failed",error=str(error) if isinstance(error,RuntimeError) else type(error).__name__)
            print(json.dumps(report,indent=2));raise SystemExit(1) from None
    if args.browser:
        root=Path(__file__).resolve().parents[2]
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
        environment["PCB_E2E_PROVIDER_PROPOSALS"]=json.dumps({"email":email,"password":password,"project_id":project["project_id"],"cases":fixtures})
        browser_report=root/"client/test-results/provider-proposals-report.json";environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(browser_report)
        node=shutil.which("node");assert node,"Node and Chrome are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-provider-proposals.spec.ts","--workers=1","--output=test-results/provider-proposals-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=600)
        stats=json.loads(browser_report.read_bytes())["stats"];assert stats["expected"]==len(fixtures) and stats["unexpected"]==0 and stats["skipped"]==0
        report["real_browser_model_navigation_explicit_commit_and_undo"]=True
    report.update(verification="passed",inference_used=True);print(json.dumps(report,indent=2))


if __name__=="__main__":main()
