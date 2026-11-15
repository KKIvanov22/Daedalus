"""Real owned canonical reads, saved precision and optional provider/browser proof."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import time
import uuid

from analysis_qa import Api
from browser_qa import run_browser
from server.domain.board_changes import canonical_json, content_hash


def verify(model=False):
    api=Api();name="exact_reads_"+uuid.uuid4().hex[:16]
    email,password=name+"@example.com",secrets.token_urlsafe(32)
    owner=api.request("/auth/register",{"username":name,"email":email,"display_name":"Exact target QA","password":password},expected=201)["access_token"]
    foreign=api.register()
    project=api.request("/projects",{"name":"Canonical target QA"},owner,201)
    saved=api.request(f"/projects/{project['project_id']}/boards",{"name":"Exact source precision","width_nm":100_000_000,"height_nm":80_000_000},owner,201)
    bid=saved["board_id"];parts=[str(uuid.uuid4()) for _ in range(2)]
    definition=next(row for row in saved["board"]["component_definitions"] if row["generic_type"]=="resistor")
    footprint=next(row for row in saved["board"]["footprint_definitions"] if row["name"].startswith("resistor_"))
    properties={f"source_{i}":"μ🙂"*400 for i in range(4)}
    operations=[{"operation_id":str(uuid.uuid4()),"type":"place_component","payload":{"component_id":identifier,"definition_id":definition["id"],"footprint_id":footprint["id"],"reference":f"R{index+1}","position":{"x":30_000_001+index*20_000_000,"y":40_000_003},"properties":properties if index==0 else {}}} for index,identifier in enumerate(parts)]
    committed=api.request(f"/boards/{bid}/commits",{"base_revision_id":saved["revision_id"],"client_commit_id":str(uuid.uuid4()),"operations":operations},owner,201)
    saved=api.request(f"/boards/{bid}",token=owner);rev=saved["revision"]
    path=f"/assistant/boards/{bid}/tools"
    body={"expected_rev":rev,"tool":"get_edit_target","collection":"components","target":parts[0]}
    def read(**values):return api.request(path,{**body,**values},owner)
    inventory=read(tool="list_edit_targets",limit=1)
    assert inventory["status"]=="partial" and inventory["data"]["targets"][0]["id"]==parts[0]
    assert read(tool="list_edit_targets",limit=1,cursor=inventory["data"]["next_cursor"])["data"]["targets"][0]["id"]==parts[1]
    assert read(tool="list_edit_targets",limit=1,query="R2",cursor=inventory["data"]["next_cursor"])["status"]=="invalid_request"
    fields=["position","rotation_degrees","locked"]
    exact=read(fields=fields,max_characters=4096)["data"]
    expected={"position":{"x":30_000_001,"y":40_000_003},"rotation_degrees":0,"locked":False}
    assert json.loads(exact["content_fragment"])==expected and exact["fragment_is_full_section"]
    source=next(row for row in saved["board"]["components"] if row["id"]==parts[0])
    assert exact["entity_sha256"]==content_hash(source) and exact["section_sha256"]==content_hash(expected)
    discovery=read()["data"];assert "definition_id" in discovery["available_fields"] and discovery["content_fragment"] is None
    cursor=None;fragments=[];offset=0;first_cursor=None
    while True:
        result=read(fields=["properties"],max_characters=1024,cursor=cursor)
        data=result["data"];assert data["offset"]==offset
        assert len(json.dumps(result,separators=(",",":")).encode())<=32000
        fragments.append(data["content_fragment"]);offset+=len(data["content_fragment"])
        cursor=data["next_cursor"];first_cursor=first_cursor or cursor
        if data["complete"]:break
        assert cursor and result["status"]=="partial" and not data["fragment_is_full_section"]
    assert "".join(fragments)==canonical_json({"properties":properties})
    assert data["section_sha256"]==content_hash({"properties":properties})
    assert read(fields=["properties"],max_characters=1024,cursor=first_cursor+"tampered")["status"]=="invalid_request"
    assert read(fields=["properties"],max_characters=1024,cursor=first_cursor,target=parts[1])["status"]=="invalid_request"
    for selected in [["*"],["position.x"],["position","position"]]:assert read(fields=selected)["status"]=="invalid_request"
    api.request(path,body,expected=401);api.request(path,body,foreign,404)
    api.request(path,{**body,"owner_user_id":str(uuid.uuid4())},owner,422)
    assert read(target=str(uuid.uuid4()))["status"]=="invalid_request"
    for collection in ["component_definitions","footprint_definitions","terminals","board"]:
        rows=read(tool="list_edit_targets",collection=collection,limit=50)["data"]["targets"]
        assert rows
        page=read(collection=collection,target=rows[0]["id"])["data"]
        assert page["entity_hash_scope"]==("board_fields" if collection=="board" else "canonical_entity")
    unchanged=api.request(f"/boards/{bid}",token=owner)
    assert unchanged["revision_id"]==committed["revision_id"] and unchanged["board"]==saved["board"]
    committed=api.request(f"/boards/{bid}/commits",{"base_revision_id":committed["revision_id"],"client_commit_id":str(uuid.uuid4()),"operations":[{"operation_id":str(uuid.uuid4()),"type":"move_component","payload":{"component_id":parts[1],"position":{"x":50_000_007,"y":40_000_009}}}]},owner,201)
    api.request(path,body,owner,409)
    saved=api.request(f"/boards/{bid}",token=owner);rev=saved["revision"];body["expected_rev"]=rev
    assert read(fields=["properties"],max_characters=1024,cursor=first_cursor)["status"]=="invalid_request"
    assert json.loads(read(fields=fields,max_characters=4096)["data"]["content_fragment"])==expected
    result={"verification":"passed","board_id":bid,"revision":rev,"exact_nanometres":expected["position"],"lossless_unicode_characters":offset,"pagination_ownership_and_closed_fields":True,"stale_revision_and_cursor_denied":True,"reads_leave_revision_unchanged":True,"inference_used":False}
    fixture={"email":email,"password":password,"project_id":project["project_id"],"board_id":bid,"rev":rev,"component_id":parts[0],"expected":expected}
    if model:
        capabilities=api.request("/assistant/capabilities",token=owner)
        assert capabilities["ready"],capabilities["error_code"]
        session=api.request("/assistant/sessions",{"board_id":bid,"expected_rev":rev,"provider_consent":True},owner,201)
        session_path=f"/assistant/sessions/{session['session_id']}"
        message=api.request(session_path+"/messages",{"client_request_id":str(uuid.uuid4()),"expected_rev":rev,"text":"Inspect R1's saved canonical position in exact integer nanometres, rotation and locked flag. Discover its ID with the edits toolset and read those exact fields with get_edit_target. Cite that actual evidence and report the exact x/y integers in nm. The rounded micrometre projection cannot establish these values. Do not edit the board or create a proposal. Do not claim engineering readiness."},owner,202)
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            turn=next(row for row in api.request(session_path,token=owner)["messages"] if row["message_id"]==message["message_id"])
            if turn["status"] not in {"pending","running"}:break
            time.sleep(1)
        else:raise AssertionError("Real provider turn did not finish within 180 seconds")
        assert turn["status"]=="completed",{"status":turn["status"],"error_code":turn["error_code"]}
        evidence=api.request(session_path+f"/messages/{message['message_id']}/evidence",token=owner)["runs"]
        exact_runs=[row for row in evidence if row["tool"]=="get_edit_target" and row["result"]["status"]=="ok" and row["result"]["data"]["target_id"]==parts[0]]
        assert exact_runs and any(row["call_id"] in turn["response"]["evidence_ids"] for row in exact_runs)
        assert any(json.loads(row["result"]["data"]["content_fragment"]).get("position")==expected["position"] for row in exact_runs)
        answer=turn["response"]["answer_markdown"].replace(",","").replace("_","").replace(" ","")
        assert "30000001" in answer and "40000003" in answer
        assert not turn["response"]["actions"] and turn["response"]["proposal_id"] is None
        assert api.request(f"/boards/{bid}",token=owner)["revision_id"]==committed["revision_id"]
        fixture.update(session_id=session["session_id"],message_id=message["message_id"])
        result.update(inference_used=True,provider=capabilities["provider"],model=capabilities["model"],session_id=session["session_id"],message_id=message["message_id"],tools=sorted({row["tool"] for row in evidence}),usage=turn["usage"])
    return result,fixture


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--model",action="store_true");parser.add_argument("--browser",action="store_true");args=parser.parse_args()
    result,fixture=verify(args.model)
    if args.browser:
        root=Path(__file__).resolve().parents[2]
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
        environment["PCB_E2E_EDIT_TARGETS"]=json.dumps(fixture)
        report=root/"client/test-results/edit-targets-report.json";environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
        node=shutil.which("node");assert node,"Node and Chrome are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-edit-targets.spec.ts","--workers=1","--output=test-results/edit-targets-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=180)
        stats=json.loads(report.read_bytes())["stats"];assert stats["expected"]==1 and stats["unexpected"]==0 and stats["skipped"]==0
        result["real_browser_exact_reads"]=True
    print(json.dumps(result,indent=2))
