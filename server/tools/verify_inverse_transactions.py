"""Real PostgreSQL inverse staging/rollback/recovery and canonical rule checks.

Fresh QA boards only. The companion metadata tests a shared transaction; it is
not a substitute approval credential/audit implementation. No inference runs.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import uuid

from sqlalchemy import func, select

from analysis_qa import Api
from browser_qa import run_browser
from server.assistant.proposal_store import ProposalStore
from server.database import SessionLocal
from server.domain.inverse_transactions import make_inverse
from server.domain.serialization import from_payload
from server.models import PcbBoard, PcbBoardArchiveJob, PcbBoardRevision, PcbBoardRevisionOperation, Project, ValidationRun
from server.services.pcb_service import CommitIdReuseError, PcbService, StaleRevisionError


def operation(kind,payload):
    return {"operation_id":str(uuid.uuid4()),"operation_version":1,"type":kind,"payload":payload}


def verify():
    api=Api();owner=api.register()
    user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    project=api.request("/projects",{"name":"Inverse transaction QA","description":"Before inverse"},owner,201)
    saved=api.request(f"/projects/{project['project_id']}/boards",{"name":"Exact inverse QA","width_nm":100_000_000,"height_nm":80_000_000},owner,201)
    board_id,initial_id=uuid.UUID(saved["board_id"]),uuid.UUID(saved["revision_id"])
    component,net=uuid.uuid4(),uuid.uuid4()
    with SessionLocal() as db:
        service=PcbService(db);board=service.board_for_owner(board_id,user)
        initial=service.revision_for_board(board).canonical_payload
        prepared=service.prepare_operations(board,initial_id,[operation("create_net",{"net_id":str(net),"name":"SIGNAL"}),
            operation("place_component",{"component_id":str(component),"definition_id":initial["component_definitions"][0]["id"],"footprint_id":initial["footprint_definitions"][0]["id"],"reference":"R1","position":{"x":30_000_001,"y":40_000_003},"properties":{"Purpose":"Exact inverse QA"}})])
        prepared += [operation("assign_pad_to_net",{"terminal_id":terminal,"net_id":str(net)}) for terminal in prepared[1]["payload"]["terminal_ids"].values()]
        prepared += [operation("add_track_segment",{"track_id":str(uuid.uuid4()),"net_id":str(net),"layer_id":initial["layers"][0]["id"],"width_nm":200_000,"start":{"x":5_000_000,"y":5_000_000},"end":{"x":10_000_000,"y":5_000_000}})]
    seed=api.request(f"/boards/{board_id}/commits",{"base_revision_id":str(initial_id),"client_commit_id":str(uuid.uuid4()),"operations":prepared},owner,201)
    before=seed["board"]
    forward=api.request(f"/boards/{board_id}/commits",{"base_revision_id":seed["revision_id"],"client_commit_id":str(uuid.uuid4()),"operations":[operation("delete_component",{"component_id":str(component)}),operation("set_rule",{"rule":"min_trace_width_nm","value_nm":500_003})]},owner,201)
    forward_id=uuid.UUID(forward["revision_id"])
    journal=make_inverse(from_payload(before),from_payload(forward["board"]))
    commit_id,operation_id=uuid.uuid4(),uuid.uuid4()
    with SessionLocal() as db:
        service=PcbService(db);board=ProposalStore(db).board(board_id,user,lock=True)
        revision,run,_=service.stage_inverse_commit(board,forward_id,commit_id,operation_id,journal)
        rolled_revision,rolled_run=revision.revision_id,run.validation_run_id
        db.get(Project,uuid.UUID(project["project_id"])).description="Must roll back"
        db.flush()
        with SessionLocal() as observer:
            assert observer.get(PcbBoard,board_id).current_revision==3
            assert observer.get(PcbBoardRevision,rolled_revision) is None
            assert observer.get(ValidationRun,rolled_run) is None
            assert observer.scalar(select(func.count()).select_from(PcbBoardArchiveJob).where(PcbBoardArchiveJob.board_revision_id==rolled_revision))==0
            assert observer.get(Project,uuid.UUID(project["project_id"])).description=="Before inverse"
        db.rollback()
    with SessionLocal() as db:
        assert db.get(PcbBoardRevision,rolled_revision) is None
        assert db.get(ValidationRun,rolled_run) is None
        assert db.get(PcbBoard,board_id).current_revision==3

    def publish():
        with SessionLocal() as db:
            service=PcbService(db);board=ProposalStore(db).board(board_id,user,lock=True)
            revision,run,_=service.stage_inverse_commit(board,forward_id,commit_id,operation_id,journal)
            identifier=revision.revision_id
            db.get(Project,uuid.UUID(project["project_id"])).description="Inverse committed together"
            db.commit()
            return identifier
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:publish(),range(2)))
    assert results[0]==results[1]
    inverse_id=results[0]
    restored=api.request(f"/boards/{board_id}",token=owner)
    expected=json.loads(json.dumps(before));expected["revision"]=4
    assert restored["revision_id"]==str(inverse_id) and restored["board"]==expected
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(PcbBoardRevision).where(PcbBoardRevision.board_id==board_id))==4
        assert db.scalar(select(func.count()).select_from(ValidationRun).where(ValidationRun.board_revision_id==inverse_id))==1
        assert db.scalar(select(func.count()).select_from(PcbBoardArchiveJob).where(PcbBoardArchiveJob.board_revision_id==inverse_id))==1
        logged=db.scalar(select(PcbBoardRevisionOperation).where(PcbBoardRevisionOperation.board_revision_id==inverse_id))
        assert logged.operation_type=="apply_inverse" and logged.payload==journal.model_dump(mode="json")
        assert db.get(Project,uuid.UUID(project["project_id"])).description=="Inverse committed together"
    later=api.request(f"/boards/{board_id}/commits",{"base_revision_id":str(inverse_id),"client_commit_id":str(uuid.uuid4()),"operations":[operation("create_net",{"net_id":str(uuid.uuid4()),"name":"Later edit"})]},owner,201)
    with SessionLocal() as db:
        service=PcbService(db);board=ProposalStore(db).board(board_id,user,lock=True)
        revision,_,connectivity=service.stage_inverse_commit(board,forward_id,commit_id,operation_id,journal)
        assert revision.revision_id==inverse_id and connectivity is None
        db.commit()
        try:
            service.stage_inverse_commit(board,forward_id,commit_id,uuid.uuid4(),journal)
        except CommitIdReuseError:db.rollback()
        else:raise AssertionError("Changed inverse retry was accepted")
        try:
            service.stage_inverse_commit(board,forward_id,uuid.uuid4(),uuid.uuid4(),journal)
        except StaleRevisionError:db.rollback()
        else:raise AssertionError("Stale inverse request was accepted")
    # A journal is not a public canonical operation or self-issued permission.
    api.request(f"/boards/{board_id}/commits",{"base_revision_id":later["revision_id"],"client_commit_id":str(uuid.uuid4()),"operations":[operation("apply_inverse",journal.model_dump(mode="json"))]},owner,422)
    assert api.request(f"/boards/{board_id}",token=owner)["revision_id"]==later["revision_id"]
    return {"verification":"passed","board_id":str(board_id),"forward_revision_id":str(forward_id),"inverse_revision_id":str(inverse_id),
        "exact_entities_terminal_ids_metadata_and_order_restored":True,"new_revision_created":True,"uncommitted_work_private":True,
        "inverse_validation_outbox_and_companion_rollback":True,"concurrent_retry_single_publication":True,
        "retry_after_later_revision_recovers_original":True,"changed_and_stale_requests_rejected":True,
        "public_inverse_operation_rejected":True,"proposal_approval_tested":False,"inference_used":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser",action="store_true")
    args=parser.parse_args()
    result=verify()
    if args.browser:
        root=Path(__file__).resolve().parents[2]
        allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        env={key:value for key,value in os.environ.items() if key.upper() in allowed}
        report=root/"client/test-results/inverse-transactions-report.json"
        env["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
        node=shutil.which("node");assert node,"Node and Chrome are required"
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/proposal-previews.spec.ts","--workers=1","--output=test-results/inverse-transactions-runtime","--reporter=line,json"],cwd=root/"client",env=env,timeout=300)
        stats=json.loads(report.read_bytes())["stats"]
        assert stats["expected"]==2 and stats["unexpected"]==0 and stats["skipped"]==0
        result["real_browser_preview_and_rule_workflows"]=2
    print(json.dumps(result,indent=2))


if __name__=="__main__":main()
