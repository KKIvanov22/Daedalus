"""Actual PostgreSQL immutable-preview lifecycle checks using fresh QA boards.

This does not approve or commit a proposal and performs no inference.
"""
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError

from analysis_qa import Api
from browser_qa import run_browser
from server.assistant.proposal_operations import CreateProposalRequest
from server.assistant.proposal_store import ProposalSettings, ProposalStore, erase_owner_previews, expire_previews
from server.database import SessionLocal
from server.models import AssistantEditProposal, PcbBoard, PcbBoardRevision, User
from server.services.pcb_service import StaleRevisionError


def expect_http(status, function):
    try:
        function()
    except HTTPException as error:
        assert error.status_code == status, (error.status_code, status)
    else:
        raise AssertionError(f"Expected HTTP {status}")


def verify():
    api = Api()
    owner, foreign = api.register(), api.register()
    user = uuid.UUID(api.request("/auth/me", token=owner)["user_id"])
    other = uuid.UUID(api.request("/auth/me", token=foreign)["user_id"])
    project = api.request("/projects", {"name":"Immutable preview QA","description":"Real proposal preview lifecycle"}, owner, 201)
    saved = api.request(f"/projects/{project['project_id']}/boards", {"name":"Preview QA","width_nm":100_000_000,"height_nm":80_000_000}, owner, 201)
    board, base = uuid.UUID(saved["board_id"]), uuid.UUID(saved["revision_id"])
    request = CreateProposalRequest(client_request_id=uuid.uuid4(), expected_revision_id=base,
        rationale="Explicit preview QA", expected_benefit="Verify real lifecycle; no engineering benefit claimed", risks=["Unapproved test preview"],
        operations=[{"type":"create_net","payload":{"net_id":str(uuid.uuid4()),"name":"Preview-only net"}}])
    with SessionLocal() as db:
        store = ProposalStore(db)
        first = store.create(board, user, request)
        identifier = uuid.UUID(first["proposal_id"])
        assert first["status"] == "draft"
        row = store.owned(identifier,user,body=True)
        text = store.artifact(row,store.clock())
        assert hashlib.sha256(text.encode()).hexdigest() == first["payload_sha256"]
        operation_ids = [item["operation_id"] for item in json.loads(text)["prepared_operations"]]
        descriptors=store.changes(identifier,user,limit=1)
        assert descriptors["total"]>=1 and len(descriptors["changes"])==1
        detail=store.change(identifier,user,0)
        assert detail["before"] is None
        assert detail["after"]["name"]=="Preview-only net"
        db.rollback()
        second = store.create(board,user,request)
        assert second == first
        assert [item["operation_id"] for item in json.loads(store.artifact(store.owned(identifier,user,body=True),store.clock()))["prepared_operations"]] == operation_ids
        expect_http(404,lambda:store.owned(identifier,other,body=True))
        expect_http(404,lambda:store.create(board,other,request))
        expect_http(409,lambda:store.create(board,user,request.model_copy(update={"rationale":"Different request"})))
        expect_http(409,lambda:store.dismiss(identifier,user,"0"*64))
        db.rollback()
        # The database itself rejects payload, scope and metadata rewriting.
        for changes in [{"payload_json":"{}"},{"owner_user_id":other},{"base_revision":2},{"preview_sha256":"0"*64}]:
            try:
                with db.begin_nested():
                    db.execute(update(AssistantEditProposal).where(AssistantEditProposal.proposal_id==identifier).values(**changes))
            except DBAPIError:
                pass
            else:
                raise AssertionError("Database accepted immutable preview rewrite")
        db.rollback()
        # A surrounding rollback must also undo a valid one-way erasure.
        with db.begin_nested() as savepoint:
            row = store.owned(identifier,user,lock=True)
            row.payload_json, row.erased_at, row.erasure_reason = None, store.clock(), "dismissed"
            db.flush()
            savepoint.rollback()
        assert store.artifact(store.owned(identifier,user,body=True),store.clock()) == text
        dismissed = store.dismiss(identifier,user,first["payload_sha256"])
        assert dismissed["status"] == "dismissed"
        expect_http(410,lambda:store.artifact(store.owned(identifier,user,body=True),store.clock()))
        assert store.create(board,user,request) == dismissed
        assert store.dismiss(identifier,user,first["payload_sha256"]) == dismissed
        # Dismissal frees body storage, but does not evade daily admission.
        limited = ProposalStore(db,ProposalSettings(user_daily=1))
        expect_http(429,lambda:limited.create(board,user,request.model_copy(update={"client_request_id":uuid.uuid4()})))
        db.rollback()
        past = store.clock()-timedelta(days=2)
        store.clock = lambda:past
        expired = store.create(board,user,request.model_copy(update={"client_request_id":uuid.uuid4()}))
        expired_id = uuid.UUID(expired["proposal_id"])
        del store.clock
        expect_http(410,lambda:store.artifact(store.owned(expired_id,user,body=True),store.clock()))
        expire_previews(db)
        assert store.owned(expired_id,user).erasure_reason == "expired"
        past = store.clock()-timedelta(days=40)
        store.clock = lambda:past
        old = store.create(board,user,request.model_copy(update={"client_request_id":uuid.uuid4()}))
        del store.clock
        expire_previews(db)
        expect_http(404,lambda:store.owned(uuid.UUID(old["proposal_id"]),user))
        # Logout cleanup erases bodies and preserves the original namespace.
        logout_request = request.model_copy(update={"client_request_id":uuid.uuid4()})
        logout = store.create(board,user,logout_request)
        db.scalar(select(User.user_id).where(User.user_id==user).with_for_update())
        assert erase_owner_previews(db,user,store.clock()) == 1
        db.commit()
        assert store.create(board,user,logout_request)["status"] == "logout"
        assert store.page(board,user,limit=1)["next_cursor"] is not None
        assert db.get(PcbBoard,board).current_revision == 1
        assert db.scalar(select(func.count()).select_from(PcbBoardRevision).where(PcbBoardRevision.board_id==board)) == 1
    race_request=request.model_copy(update={"client_request_id":uuid.uuid4()})
    def concurrent_create():
        with SessionLocal() as db:
            return ProposalStore(db).create(board,user,race_request)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:concurrent_create(),range(2)))
    assert results[0]==results[1]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(AssistantEditProposal).where(AssistantEditProposal.owner_user_id==user,AssistantEditProposal.client_request_id==race_request.client_request_id))==1
    # Advance through the genuine editor API, then recover the original receipt.
    committed = api.request(f"/boards/{board}/commits", {"base_revision_id":str(base),"client_commit_id":str(uuid.uuid4()),
        "operations":[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"create_net","payload":{"net_id":str(uuid.uuid4()),"name":"Real editor net"}}]}, owner, 201)
    with SessionLocal() as db:
        store = ProposalStore(db)
        assert store.create(board,user,request)["proposal_id"] == str(identifier)
        try:
            store.create(board,user,request.model_copy(update={"client_request_id":uuid.uuid4()}))
        except StaleRevisionError:
            db.rollback()
        else:
            raise AssertionError("New stale proposal was admitted")
        assert db.get(PcbBoard,board).current_revision == 2
    return {"verification":"passed","board_id":str(board),"base_revision_id":str(base),"proposal_id":str(identifier),
        "editor_revision_id":committed["revision_id"],"exact_retry_identity":True,"foreign_owner_denied":True,
        "database_immutability":True,"erasure_rollback":True,"dismissal_receipt_retained":True,
        "daily_limit_survives_dismissal":True,"expiry_and_logout_body_erasure":True,"bounded_receipt_expiry":True,
        "stale_new_intent_rejected":True,"stale_original_receipt_recovered":True,"preview_did_not_mutate_board":True,
        "concurrent_duplicate_single_admission":True,"proposal_approval_tested":False,"inference_used":False}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser",action="store_true")
    args=parser.parse_args()
    result=verify()
    if args.browser:
        root=Path(__file__).resolve().parents[2]
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
        report=root/"client/test-results/proposal-previews-report.json"
        environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
        node=shutil.which("node")
        assert node,"Node and Chrome are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/proposal-previews.spec.ts","--workers=1","--output=test-results/proposal-previews-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=240)
        stats=json.loads(report.read_bytes())["stats"]
        assert stats["expected"]==2 and stats["unexpected"]==0 and stats["skipped"]==0
        result["real_browser_gateway_lifecycle"]=True
    print(json.dumps(result,indent=2))
