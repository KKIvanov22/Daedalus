"""Closed wire intent through actual preview and optional approved editor undo.

No inference is substituted: this verifies the transport/canonical boundary
with fresh QA commands while model draft admission remains unavailable.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import uuid

from analysis_qa import Api
from browser_qa import run_browser
from server.assistant.proposal_wire import proposal_wire_contract


def verify():
    api=Api();name="wire_intent_"+uuid.uuid4().hex[:16]
    email,password=name+"@example.com",secrets.token_urlsafe(32)
    owner=api.request("/auth/register",{"username":name,"email":email,"display_name":"Canonical transport QA","password":password},expected=201)["access_token"]
    project=api.request("/projects",{"name":"Closed intent transport QA"},owner,201)
    board=api.request(f"/projects/{project['project_id']}/boards",{"name":"Wire omission precision QA","width_nm":100_000_000,"height_nm":80_000_000},owner,201)
    bid=board["board_id"];component_id=str(uuid.uuid4());net_id=str(uuid.uuid4())
    definition=next(row for row in board["board"]["component_definitions"] if row["generic_type"]=="resistor")
    footprint=next(row for row in board["board"]["footprint_definitions"] if row["name"].startswith("resistor_"))
    api.request(f"/boards/{bid}/commits",{"base_revision_id":board["revision_id"],"client_commit_id":str(uuid.uuid4()),"operations":[{"operation_id":str(uuid.uuid4()),"type":"place_component","payload":{"component_id":component_id,"definition_id":definition["id"],"footprint_id":footprint["id"],"reference":"R1","value":"100k","position":{"x":20_000_007,"y":30_000_009},"properties":{"μ🙂":"Retain this exact source text"}}}]},owner,201)
    board=api.request(f"/boards/{bid}",token=owner)
    intent={"rationale":"Review the exact transported commands","expected_benefit":"QA claim only; no engineering improvement established","risks":["No scenario analyses were requested"],"operations":[
        {"type":"update_component_properties","payload":{"component_id":component_id,"value":""}},
        {"type":"move_component","payload":{"component_id":component_id,"position":{"x":30_000_001,"y":40_000_003}}},
        {"type":"create_net","payload":{"net_id":net_id,"name":"Explicit null class","class_id":None}},
        {"type":"set_rule","payload":{"rule":"min_clearance_nm","value_nm":0}}]}
    contract=proposal_wire_contract([item["type"] for item in intent["operations"]]);wire=contract.encode(intent)
    assert wire["operations"][0]["payload"]["properties"]=={"present":False}
    assert wire["operations"][2]["payload"]["class_id"]=={"present":True,"value":None}
    decoded=contract.decode(wire).model_dump(mode="json",exclude_unset=True)
    assert decoded==intent
    receipt=api.request(f"/assistant/boards/{bid}/proposals",{**decoded,"client_request_id":str(uuid.uuid4()),"expected_revision_id":board["revision_id"]},owner,201)
    path=f"/assistant/proposals/{receipt['proposal_id']}";artifact=api.request(path+"/artifact",token=owner)
    assert "properties" not in artifact["prepared_operations"][0]["payload"]
    proposed=next(row for row in artifact["preview"]["components"] if row["id"]==component_id)
    original=next(row for row in board["board"]["components"] if row["id"]==component_id)
    assert proposed["properties"]==original["properties"] and proposed["value"]==""
    assert proposed["position"]=={"x":30_000_001,"y":40_000_003}
    assert next(row for row in artifact["preview"]["nets"] if row["id"]==net_id)["class_id"] is None
    assert artifact["preview"]["constraints"]["min_clearance_nm"]==0
    api.request(path+"/commit",{"client_request_id":str(uuid.uuid4()),"expected_revision_id":board["revision_id"],"payload_sha256":receipt["payload_sha256"]},owner,422)
    unchanged=api.request(f"/boards/{bid}",token=owner)
    assert unchanged["revision_id"]==board["revision_id"] and unchanged["board"]==board["board"]
    result={"verification":"passed","board_id":bid,"proposal_id":receipt["proposal_id"],"base_revision":board["revision"],"typed_mixed_operations":len(intent["operations"]),"omission_null_empty_zero_and_exact_nm_preserved":True,"preview_does_not_publish":True,"inference_used":False}
    fixture={"email":email,"password":password,"project_id":project["project_id"],"board_id":bid,"proposal_id":receipt["proposal_id"],"base":board["board"],"preview":artifact["preview"]}
    return result,fixture


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--browser",action="store_true");args=parser.parse_args()
    result,fixture=verify()
    if args.browser:
        root=Path(__file__).resolve().parents[2]
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
        environment["PCB_E2E_PROPOSAL_WIRE"]=json.dumps(fixture)
        report=root/"client/test-results/proposal-wire-report.json";environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
        node=shutil.which("node");assert node,"Node and Chrome are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-proposal-wire.spec.ts","--workers=1","--output=test-results/proposal-wire-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=300)
        stats=json.loads(report.read_bytes())["stats"];assert stats["expected"]==1 and stats["unexpected"]==0 and stats["skipped"]==0
        result["real_editor_explicit_commit_and_exact_undo"]=True
    print(json.dumps(result,indent=2))
