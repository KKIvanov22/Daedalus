"""Owned history survives QA receipt removal; real HTTP commits use API runtime."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import uuid

from sqlalchemy import delete, event

from analysis_qa import Api
from browser_qa import run_browser
from server.database import SessionLocal
from server.assistant.proposal_authorization import ApprovalStore
from server.models import AssistantEditProposal


def verify():
    api=Api();name="edit_history_"+uuid.uuid4().hex[:16]
    email,password=name+"@example.com",secrets.token_urlsafe(32)
    owner=api.request("/auth/register",{"username":name,"email":email,"display_name":"Retained edit history QA","password":password},expected=201)["access_token"]
    foreign=api.register();user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    project=api.request("/projects",{"name":"Retained edit history QA"},owner,201)
    board=api.request(f"/projects/{project['project_id']}/boards",{"name":"Receipt-independent history","width_nm":100_000_000,"height_nm":80_000_000},owner,201)
    base=board["revision_id"];transactions=[];receipts=[]
    original_width=board["board"]["constraints"]["min_trace_width_nm"]
    def publish(target,base,rule,value):
        receipt=api.request(f"/assistant/boards/{target}/proposals",{"client_request_id":str(uuid.uuid4()),"expected_revision_id":base,
            "rationale":"Inspect this exact rule edit","expected_benefit":"Explicit QA assumption only","risks":["No SPICE or thermal scenario was run"],"operations":[{"type":"set_rule","payload":{"rule":rule,"value_nm":value}}]},owner,201)
        artifact=api.request(f"/assistant/proposals/{receipt['proposal_id']}/artifact",token=owner)
        grant=api.request(f"/assistant/proposals/{receipt['proposal_id']}/approve",{"client_request_id":str(uuid.uuid4()),"expected_revision_id":base,"payload_sha256":receipt["payload_sha256"],"checks_sha256":artifact["checks_sha256"],"acknowledge_risks":True},owner,201)
        tx=api.request(f"/assistant/proposals/{receipt['proposal_id']}/commit",{"client_request_id":str(uuid.uuid4()),"approval_id":grant["approval_id"],"approval_token":grant["approval_token"],"expected_revision_id":base,"payload_sha256":receipt["payload_sha256"]},owner,201)
        return receipt,tx
    for rule,value in [("min_clearance_nm",0),("min_trace_width_nm",200_003)]:
        receipt,tx=publish(board["board_id"],base,rule,value)
        receipts.append(uuid.UUID(receipt["proposal_id"]));transactions.append(tx);base=tx["committed_revision_id"]
    # Only the two receipts created above are removed. This exercises the same
    # deletion boundary as fixed receipt retention without altering deadlines.
    with SessionLocal() as db:
        removed=db.execute(delete(AssistantEditProposal).where(AssistantEditProposal.owner_user_id==user,
            AssistantEditProposal.board_id==uuid.UUID(board["board_id"]),AssistantEditProposal.proposal_id.in_(receipts))).rowcount
        assert removed==2;db.commit()
        statements=[]
        def observe(connection,cursor,statement,parameters,context,executemany):
            if statement.lstrip().upper().startswith("SELECT"):statements.append(statement)
        connection=db.connection();event.listen(connection,"before_cursor_execute",observe)
        try:page=ApprovalStore(db).page(uuid.UUID(board["board_id"]),user,limit=2)
        finally:event.remove(connection,"before_cursor_execute",observe)
        assert len(statements)==2,len(statements)
        assert all(not any(name in statement for name in [".inverse_json",".audit_json",".result_json"]) for statement in statements)
        assert len(page["transactions"])==2
    path=f"/assistant/boards/{board['board_id']}/transactions"
    first=api.request(path+"?limit=1",token=owner);second=api.request(path+"?limit=1&before="+first["next_cursor"],token=owner)
    assert [first["transactions"][0]["transaction_id"],second["transactions"][0]["transaction_id"]]==[transactions[1]["transaction_id"],transactions[0]["transaction_id"]]
    assert second["next_cursor"] is None and first["transactions"][0]["is_current"] is True and second["transactions"][0]["is_current"] is False
    api.request(path,token=foreign,expected=404);api.request(path,expected=401);api.request(path+"?limit=21",token=owner,expected=422)
    other=api.request(f"/projects/{project['project_id']}/boards",{"name":"Foreign cursor target","width_nm":20_000_000,"height_nm":20_000_000},owner,201)
    api.request(f"/assistant/boards/{other['board_id']}/transactions?before={transactions[0]['transaction_id']}",token=owner,expected=404)
    for identifier in receipts:api.request(f"/assistant/proposals/{identifier}",token=owner,expected=404)
    # Advance another fresh QA board through the real editor API after the
    # page scope check, proving head flags do not reuse a cached old head.
    race_board=api.request(f"/projects/{project['project_id']}/boards",{"name":"History head race QA","width_nm":20_000_000,"height_nm":20_000_000},owner,201)
    _,race_tx=publish(race_board["board_id"],race_board["revision_id"],"min_clearance_nm",0)
    with SessionLocal() as db:
        store=ApprovalStore(db);owned_board=store.previews.board
        def interleaved(identifier,actor):
            cached=owned_board(identifier,actor)
            assert cached.current_revision==2
            api.request(f"/boards/{identifier}/commits",{"base_revision_id":race_tx["committed_revision_id"],"client_commit_id":str(uuid.uuid4()),
                "operations":[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"set_rule","payload":{"rule":"min_clearance_nm","value_nm":123_457}}]},owner,201)
            return cached
        store.previews.board=interleaved
        raced=store.page(uuid.UUID(race_board["board_id"]),user)
        assert len(raced["transactions"])==1 and raced["transactions"][0]["is_current"] is False
    result={"verification":"passed","board_id":board["board_id"],"transaction_ids":[tx["transaction_id"] for tx in transactions],"removed_qa_receipts":2,
        "stable_keyset_pages":True,"interleaved_commit_head_flags_correct":True,"foreign_and_cross_board_cursors_denied":True,"metadata_queries":2,"large_audit_inverse_result_bodies_loaded":False,"inference_used":False}
    fixture={"email":email,"password":password,"project_id":project["project_id"],"board_id":board["board_id"],"transaction_id":transactions[-1]["transaction_id"],"original_width_nm":original_width,"recovery":{"proposal_id":transactions[-1]["proposal_id"],"board_id":board["board_id"],"owner_user_id":str(user),"client_request_id":transactions[-1]["client_request_id"],"approval_id":transactions[-1]["approval_id"],"expected_revision_id":transactions[-1]["base_revision_id"],"payload_sha256":transactions[-1]["payload_sha256"]}}
    return result,fixture


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--browser",action="store_true");args=parser.parse_args()
    result,fixture=verify()
    if args.browser:
        root=Path(__file__).resolve().parents[2]
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
        environment["PCB_E2E_EDIT_HISTORY"]=json.dumps(fixture)
        report=root/"client/test-results/edit-history-report.json";environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
        node=shutil.which("node");assert node,"Node and Chrome are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-edit-history.spec.ts","--workers=1","--output=test-results/edit-history-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=240)
        stats=json.loads(report.read_bytes())["stats"];assert stats["expected"]==1 and stats["unexpected"]==0 and stats["skipped"]==0
        result["real_browser_history_after_receipt_removal"]=True
    print(json.dumps(result,indent=2))
