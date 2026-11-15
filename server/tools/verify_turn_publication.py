"""Real PostgreSQL parent-wait, cancellation, logout and FK lock races.

Creates only isolated QA accounts/boards and controlled running worker records.
No pending turn is queued, no model adapter is called, and no inference result
is fabricated. Calls the actual completion/cancellation services and public API.
"""
from concurrent.futures import ThreadPoolExecutor
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import threading
import time
from unittest.mock import patch
import uuid

from sqlalchemy import func, select, text

from analysis_qa import Api
from browser_qa import run_browser
from server.api.routers.assistant import MessageRequest
from server.assistant.conversation_retention import RetentionStore
from server.assistant.sessions import SessionStore, cancel_owner_turns, digest
from server.assistant.turn_locks import lock_turn
from server.database import SessionLocal
from server.jobs import assistant_worker
from server.models import AssistantMessage, AssistantSession, PcbBoard, Project, User
from server.services.pcb_service import PcbService


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--browser",action="store_true");args=parser.parse_args()
    api=Api();name="turn_lock_"+uuid.uuid4().hex[:16]
    import secrets
    email,password=name+"@example.com",secrets.token_urlsafe(32)
    account=api.request("/auth/register",{"username":name,"email":email,"display_name":"Turn lock QA","password":password},expected=201)
    owner=account["access_token"];user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    project=api.request("/projects",{"name":"Turn parent lock QA"},owner,201)
    project_id=uuid.UUID(project["project_id"])
    ids=[];messages=[]
    def fixture(label):
        board=api.request(f"/projects/{project_id}/boards",{"name":"Controlled completion "+label,"width_nm":40_000_000,"height_nm":30_000_000},owner,201)
        session=api.request("/assistant/sessions",{"board_id":board["board_id"],"expected_rev":board["revision"],"provider_consent":True},owner,201)
        request=MessageRequest(client_request_id=uuid.uuid4(),text="Controlled lock-order fixture; no inference requested",expected_rev=board["revision"]).model_dump(mode="json")
        message_id=uuid.uuid4()
        with SessionLocal() as db:
            db.add(AssistantMessage(message_id=message_id,session_id=uuid.UUID(session["session_id"]),client_request_id=uuid.UUID(request["client_request_id"]),board_revision_id=uuid.UUID(board["revision_id"]),
                request_hash=digest(request),request=request,status="running",cancel_requested=False,model="verification/no_inference",usage={},reserved_tokens=0,
                started_at=datetime.now(timezone.utc),lease_expires_at=datetime.now(timezone.utc)+timedelta(minutes=15)))
            db.commit()
        ids.append(board["board_id"]);messages.append(message_id)
        return board,uuid.UUID(session["session_id"]),message_id

    outcomes={}
    try:
        first_revision=None
        for action in ["stale","foreign_revision","cancel","consent","delete","logout"]:
            board,session_id,message_id=fixture(action)
            first_revision=first_revision or uuid.UUID(board["revision_id"])
            if action=="foreign_revision":
                with SessionLocal() as db:
                    db.get(AssistantMessage,message_id).board_revision_id=first_revision
                    db.commit()
            started=threading.Event();worker_pid=[]
            def connection():
                db=SessionLocal()
                db.execute(text("SET LOCAL lock_timeout = '30s'"))
                worker_pid.append(db.scalar(select(func.pg_backend_pid())))
                started.set()
                return db
            with ThreadPoolExecutor(max_workers=1) as pool,SessionLocal() as blocker:
                blocker.scalar(select(User.user_id).where(User.user_id==user).with_for_update())
                blocker.scalar(select(Project.project_id).where(Project.project_id==project_id).with_for_update())
                held_board=blocker.scalar(select(PcbBoard).where(PcbBoard.board_id==uuid.UUID(board["board_id"])).with_for_update())
                blocker_pid=blocker.scalar(select(func.pg_backend_pid()))
                with patch.object(assistant_worker,"SessionLocal",connection):
                    future=pool.submit(assistant_worker.finish,message_id,error="verification_no_inference")
                    try:
                        assert started.wait(10),"Completion worker did not reach PostgreSQL"
                        deadline=time.monotonic()+10
                        while time.monotonic()<deadline:
                            blocked=blocker.scalar(text("SELECT :blocker = ANY(pg_blocking_pids(:worker))"),{"blocker":blocker_pid,"worker":worker_pid[0]})
                            if blocked:break
                            assert not future.done(),"Completion unexpectedly bypassed its parent lock"
                            time.sleep(.05)
                        else:raise AssertionError("Completion was not observed waiting on its parent")
                        # This is the critical regression: the old completion
                        # path held this session while waiting for the board.
                        blocker.scalar(select(AssistantSession.session_id).where(AssistantSession.session_id==session_id).with_for_update(nowait=True))
                        if action=="stale":
                            PcbService(blocker).stage_commit(held_board,uuid.UUID(board["revision_id"]),uuid.uuid4(),[{"operation_id":str(uuid.uuid4()),"type":"set_rule","payload":{"rule":"min_clearance_nm","value_nm":123_457}}])
                            blocker.commit()
                        elif action=="foreign_revision":blocker.commit()
                        elif action=="cancel":SessionStore(blocker).cancel(session_id,user)
                        elif action=="consent":SessionStore(blocker).consent(session_id,user,False,None)
                        elif action=="delete":RetentionStore(blocker).request_deletion(session_id,user)
                        else:
                            assert cancel_owner_turns(blocker,user)>=1
                            blocker.commit()
                    finally:blocker.rollback()
                    future.result(timeout=30)
            with SessionLocal() as db:
                message=db.get(AssistantMessage,message_id)
                assert message.status==("stale" if action in {"stale","foreign_revision"} else "cancelled")
                assert message.response is None and message.lease_expires_at is None
                outcomes[action]=message.status
            if action=="delete":
                api.request(f"/assistant/sessions/{session_id}",token=owner,expected=404)
                with SessionLocal() as db:
                    RetentionStore(db).process(session_id)
                    # The deployed cleanup worker may win this same erasure.
                    deadline=time.monotonic()+10
                    while db.scalar(select(AssistantSession.session_id).where(AssistantSession.session_id==session_id)) is not None:
                        assert time.monotonic()<deadline,"Deleted conversation was not physically erased"
                        db.rollback();time.sleep(.05)
            elif action=="stale":
                saved=api.request(f"/boards/{board['board_id']}",token=owner)
                assert saved["revision"]==2 and saved["board"]["constraints"]["min_clearance_nm"]==123_457

        board,session_id,message_id=fixture("FK compatibility")
        with SessionLocal() as db,ThreadPoolExecutor(max_workers=1) as pool:
            try:
                scope=lock_turn(db,message_id,owner_user_id=user)
                assert scope is not None
                future=pool.submit(api.request,"/assistant/sessions",{"board_id":board["board_id"],"expected_rev":board["revision"],"provider_consent":False},owner,201)
                child=future.result(timeout=10)
                assert child["session_id"]!=str(session_id)
            finally:db.rollback()
        # Exercise actual HTTP logout as well as the controlled concurrent
        # fence above. The running record cannot be claimed by the model worker.
        api.request("/auth/logout",{"refresh_token":account["refresh_token"]},owner,204)
        with SessionLocal() as db:
            message=db.get(AssistantMessage,message_id)
            assert message.status=="running" and message.cancel_requested is True
        assistant_worker.finish(message_id,error="verification_no_inference")
        with SessionLocal() as db:assert db.get(AssistantMessage,message_id).status=="cancelled"
        result={"verification":"passed","board_ids":ids,"parent_waits_confirmed_in_postgresql":len(outcomes),"session_available_while_completion_waits_on_parent":True,
            "terminal_outcomes":outcomes,"foreign_key_child_admission_not_blocked":True,"real_http_logout_cancels_inflight_turn":True,"inference_used":False}
        if args.browser:
            board,session_id,message_id=fixture("Browser logout")
            root=Path(__file__).resolve().parents[2]
            allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
            environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
            environment["PCB_E2E_TURN_LOGOUT"]=json.dumps({"email":email,"password":password,"project_id":str(project_id),"board_id":board["board_id"],"session_id":str(session_id),"message_id":str(message_id)})
            report=root/"client/test-results/turn-logout-report.json";environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
            node=shutil.which("node");assert node,"Node and Chrome are required"
            run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-turn-logout.spec.ts","--workers=1","--output=test-results/turn-logout-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=180)
            stats=json.loads(report.read_bytes())["stats"];assert stats["expected"]==1 and stats["unexpected"]==0 and stats["skipped"]==0
            with SessionLocal() as db:assert db.get(AssistantMessage,message_id).cancel_requested is True
            assistant_worker.finish(message_id,error="verification_no_inference")
            with SessionLocal() as db:assert db.get(AssistantMessage,message_id).status=="cancelled"
            result["real_browser_cross_tab_logout_cancels_running_turn"]=True
        print(json.dumps(result,indent=2))
    finally:
        # Release only controlled QA running records if an assertion failed.
        with SessionLocal() as db:
            for message in db.scalars(select(AssistantMessage).where(AssistantMessage.message_id.in_(messages),AssistantMessage.status=="running")):
                message.status="cancelled";message.cancel_requested=True;message.finished_at=datetime.now(timezone.utc);message.lease_expires_at=None
            db.commit()


if __name__=="__main__":main()
