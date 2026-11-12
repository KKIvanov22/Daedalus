"""Real source-backed recovery controls; no fabricated catalog command outcome."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import hashlib
import json
import uuid
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import delete,event,select,func,text
from sqlalchemy.exc import DBAPIError

from server.assistant.catalog_submissions import INPUT,SubmissionStore,SubmissionSettings,SubmissionReceipt,expire_submissions
from server.database import SessionLocal
from server.models import CatalogSubmission,ComponentSpecRevision,ComponentCatalogPart,PcbBoard,Project


def verify_lock_scope(board_id,uid):
    # Real independent PostgreSQL connections prove that a reused scope keeps
    # its board fence, and that root/savepoint rollback cannot reuse lost locks.
    for nested in [False,True]:
        with SessionLocal() as db, SessionLocal() as contender:
            store=SubmissionStore(db)
            db.execute(text("SET LOCAL lock_timeout = '250ms'"))
            savepoint=db.begin_nested() if nested else None
            store.catalog.locked_board(board_id,uid)
            store.catalog.locked_board(board_id,uid)
            query=select(PcbBoard.board_id).where(PcbBoard.board_id==board_id).with_for_update(nowait=True)
            try:
                contender.scalar(query)
            except DBAPIError as error:
                assert getattr(error.orig,"pgcode",None)=="55P03"
                contender.rollback()
            else:
                raise AssertionError("Checked board scope did not retain its row lock")
            if savepoint:savepoint.rollback()
            else:db.rollback()
            assert contender.scalar(query)==board_id
            db.execute(text("SET LOCAL lock_timeout = '250ms'"))
            try:
                store.catalog.locked_board(board_id,uid)
            except DBAPIError as error:
                assert getattr(error.orig,"pgcode",None)=="55P03"
            else:
                raise AssertionError("Scope reused a lock released by rollback")
            finally:
                db.rollback();contender.rollback()
    return {"transaction_scoped_board_fence":True,"root_and_savepoint_rollback_recheck":True}


def verify_paging(board_id,uid,part_id):
    retained=[]
    with SessionLocal() as db:
        store=SubmissionStore(db);part=store.catalog.owned(part_id,uid)
        try:
            for _ in range(6):
                value=INPUT.validate_python({"kind":"withdrawal","part_id":str(part_id),"body":{"client_request_id":str(uuid.uuid4()),"expected_revision_id":str(part.head_revision_id),"reason":"Unexecuted explicit recovery pagination control."}})
                retained.append(store.prepare(board_id,uid,value))
            statements=[]
            def observed(_connection,_cursor,statement,_parameters,_context,_many):statements.append(statement)
            connection=db.connection();event.listen(connection,"before_cursor_execute",observed)
            try:first=store.page(board_id,uid)
            finally:event.remove(connection,"before_cursor_execute",observed)
            assert len(statements)<=5 and all(item.lstrip().upper().startswith("SELECT") and "record_json" not in item for item in statements)
            last=store.page(board_id,uid,uuid.UUID(first["next_cursor"]))
            assert len(first["submissions"])==5 and len(last["submissions"])==1 and last["next_cursor"] is None
            assert first["has_unconfirmed"] and last["has_unconfirmed"]
            assert {item["client_request_id"] for item in first["submissions"]+last["submissions"]}=={item["client_request_id"] for item in retained}
            assert all("input_json" not in item for item in first["submissions"]+last["submissions"])
        finally:
            db.rollback()
            for item in retained:store.dismiss(board_id,uid,uuid.UUID(item["client_request_id"]),SubmissionReceipt(payload_sha256=item["payload_sha256"]))
    return {"six_record_keyset_pages":True,"whole_scope_pending_on_each_page":True,"no_duplicate_or_omitted_records":True,"metadata_excludes_input":True,"bounded_batched_metadata_reads":True}


def verify(api,owner,fixture):
    board=fixture["board_id"];uid=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    board_id=uuid.UUID(board);pid=uuid.UUID(fixture["project_id"])
    part=api.request("/assistant/catalog/parts/"+fixture["part_id"],token=owner)
    path=f"/assistant/boards/{board}/catalog/submissions"
    request={"kind":"review","body":{"client_request_id":str(uuid.uuid4()),"expected_revision_id":part["head_revision_id"],"content":{**fixture["content"],"review_note":"Explicit real source recovery QA; source claims unchanged."}}}
    def count():
        with SessionLocal() as db:return db.scalar(select(func.count()).select_from(ComponentSpecRevision).where(ComponentSpecRevision.owner_user_id==uid))
    before=count();saved=api.request(path,request,owner,201);identifier=saved["client_request_id"]
    assert saved["status"]=="unconfirmed" and json.loads(saved["input_json"])==request and count()==before
    assert api.request(path,request,owner,201)["payload_sha256"]==saved["payload_sha256"]
    api.request(path,{"kind":"review","body":{**request["body"],"content":{**request["body"]["content"],"review_note":"changed"}}},owner,409)
    foreign=api.register()
    api.request(path,token=foreign,expected=404);api.request(path+"/"+identifier,token=foreign,expected=404)
    page=api.request(path,token=owner)
    assert page["has_unconfirmed"] and "input_json" not in page["submissions"][0]
    other=api.request(f"/projects/{pid}/boards",{"name":"Recovery scope rejection","width_nm":60000000,"height_nm":40000000},owner,201)
    api.request(f"/assistant/boards/{other['board_id']}/catalog/submissions/{identifier}",token=owner,expected=404)
    api.request(path+"/"+identifier+"/execute",{"payload_sha256":"0"*64},owner,409)
    receipt=SubmissionReceipt(payload_sha256=saved["payload_sha256"])
    def execute(_):
        with SessionLocal() as db:return SubmissionStore(db).execute(board_id,uid,uuid.UUID(identifier),receipt)
    with ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(execute,range(3)))
    assert len({item["revision"]["revision_id"] for item in results})==1 and count()==before+1
    recorded=api.request(path+"/"+identifier,token=owner)
    assert recorded["status"]=="recorded" and recorded["result"]["revision"]["revision_id"]==results[0]["revision"]["revision_id"]
    assert not api.request(path,token=owner)["has_unconfirmed"]
    with SessionLocal() as db:
        try:db.execute(text("UPDATE catalog_submissions SET payload_json=payload_json WHERE owner_user_id=:u"),{"u":uid})
        except DBAPIError:db.rollback()
        else:raise AssertionError("Recovery body update was accepted")
    api.request(path+"/"+identifier+"/dismiss",{"payload_sha256":saved["payload_sha256"]},owner)
    assert count()==before+1
    # Real stale rejection removes only its unrecorded recovery copy.
    stale={**request,"body":{**request["body"],"client_request_id":str(uuid.uuid4())}}
    rejected=api.request(path,stale,owner,201)
    api.request(path+"/"+rejected["client_request_id"]+"/execute",{"payload_sha256":rejected["payload_sha256"]},owner,409)
    api.request(path+"/"+rejected["client_request_id"],token=owner,expected=404)
    # Capacity and expiry are actual bounded database controls, not fake source data.
    head=api.request("/assistant/catalog/parts/"+fixture["part_id"],token=owner)
    def withdrawal():return INPUT.validate_python({"kind":"withdrawal","part_id":fixture["part_id"],"body":{"client_request_id":str(uuid.uuid4()),"expected_revision_id":head["head_revision_id"],"reason":"Unexecuted explicit recovery capacity control."}})
    retained=[]
    with SessionLocal() as db:
        store=SubmissionStore(db,SubmissionSettings(user_records=2,project_records=2))
        for _ in range(2):retained.append(store.prepare(board_id,uid,withdrawal()))
        try:store.prepare(board_id,uid,withdrawal())
        except HTTPException as error:assert error.status_code==429;db.rollback()
        else:raise AssertionError("Recovery capacity bypass")
        for item in retained:store.dismiss(board_id,uid,uuid.UUID(item["client_request_id"]),SubmissionReceipt(payload_sha256=item["payload_sha256"]))
        value=withdrawal();raw=value.model_dump_json();old=datetime.now(timezone.utc)-timedelta(days=3)
        db.add(CatalogSubmission(owner_user_id=uid,client_request_id=value.body.client_request_id,project_id=pid,board_id=board_id,payload_json=raw,payload_bytes=len(raw.encode()),payload_sha256=hashlib.sha256(raw.encode()).hexdigest(),created_at=old,expires_at=old+timedelta(hours=1)))
        db.flush()
        assert not store.page(board_id,uid)["submissions"]
        assert expire_submissions(db)>=1
        assert db.get(CatalogSubmission,(uid,value.body.client_request_id)) is None
    assert count()==before+1
    # Fault before publication commit cannot leave a result or a false recorded flag.
    with SessionLocal() as db:
        store=SubmissionStore(db);value=withdrawal();pending=store.prepare(board_id,uid,value)
        with patch.object(db,"commit",side_effect=RuntimeError("explicit commit rollback control")):
            try:store.execute(board_id,uid,value.body.client_request_id,SubmissionReceipt(payload_sha256=pending["payload_sha256"]))
            except RuntimeError:db.rollback()
            else:raise AssertionError("Commit fault did not surface")
        assert store.payload(store.owned(board_id,uid,value.body.client_request_id))["status"]=="unconfirmed"
        assert db.get(ComponentCatalogPart,uuid.UUID(fixture["part_id"])).state=="reviewed"
        store.dismiss(board_id,uid,value.body.client_request_id,SubmissionReceipt(payload_sha256=pending["payload_sha256"]))
    # Delete only newly created empty QA aggregates. Their retained unexecuted
    # intent bodies must cascade without touching the actual source catalog.
    discard=INPUT.validate_python({**request,"body":{**request["body"],"client_request_id":str(uuid.uuid4())}})
    with SessionLocal() as db:
        store=SubmissionStore(db);store.prepare(uuid.UUID(other["board_id"]),uid,discard)
        db.execute(delete(PcbBoard).where(PcbBoard.board_id==uuid.UUID(other["board_id"]),PcbBoard.project_id==pid));db.commit()
        assert db.get(CatalogSubmission,(uid,discard.body.client_request_id)) is None
    extra=api.request("/projects",{"name":"Isolated recovery deletion QA"},owner,201)
    extra_board=api.request(f"/projects/{extra['project_id']}/boards",{"name":"Empty recovery deletion QA","width_nm":60000000,"height_nm":40000000},owner,201)
    discard=INPUT.validate_python({**request,"body":{**request["body"],"client_request_id":str(uuid.uuid4())}})
    with SessionLocal() as db:
        store=SubmissionStore(db);store.prepare(uuid.UUID(extra_board["board_id"]),uid,discard)
        db.execute(delete(Project).where(Project.project_id==uuid.UUID(extra["project_id"]),Project.owner_user_id==uid));db.commit()
        assert db.get(CatalogSubmission,(uid,discard.body.client_request_id)) is None
    paging=verify_paging(board_id,uid,uuid.UUID(fixture["part_id"]))
    locks=verify_lock_scope(board_id,uid)
    return {"head_revision_id":head["head_revision_id"],"head_version":head["version"],"concurrent_once":True,"immutable_payload":True,"owner_board_isolation":True,"actual_capacity_expiry":True,"publication_rollback":True,"board_project_cascade":True,**paging,**locks}
