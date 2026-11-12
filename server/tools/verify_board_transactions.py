"""Actual PostgreSQL unit-of-work and editor browser checks; no inference.

Only fresh QA accounts/projects/boards are mutated. This verifies the shared
transaction primitive, not a completed proposal or approval implementation.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import uuid

from sqlalchemy import func, select

from analysis_qa import Api
from browser_qa import run_browser
from server.database import SessionLocal
from server.domain.serialization import to_payload
from server.models import PcbBoard, PcbBoardArchiveJob, PcbBoardRevision, Project, ValidationRun
from server.services.pcb_service import PcbService
from server.assistant.proposal_operations import CreateProposalRequest, prepare_intent


def verify():
    api = Api(); owner = api.register()
    user_id = uuid.UUID(api.request("/auth/me", token=owner)["user_id"])
    project = api.request("/projects", {"name":"Board transaction QA", "description":"Before transaction"}, owner, 201)
    saved = api.request(f"/projects/{project['project_id']}/boards", {"name":"Prepared placement QA", "width_nm":100_000_000, "height_nm":80_000_000}, owner, 201)
    board_id, base_id = uuid.UUID(saved["board_id"]), uuid.UUID(saved["revision_id"])
    commit_id = uuid.uuid4()
    with SessionLocal() as db:
        service = PcbService(db); board = service.board_for_owner(board_id, user_id)
        base = service.revision_for_board(board)
        definition, footprint = base.canonical_payload["component_definitions"][0], base.canonical_payload["footprint_definitions"][0]
        original = [{"type":"place_component", "payload":{"component_id":str(uuid.uuid4()), "definition_id":definition["id"], "footprint_id":footprint["id"], "reference":"R1", "position":{"x":50_000_000,"y":40_000_000}}}]
        intent = CreateProposalRequest(client_request_id=uuid.uuid4(), expected_revision_id=base_id, rationale="Explicit transaction QA placement", expected_benefit="Stable preview identity; no engineering benefit claimed", risks=["This is not an approved proposal"], operations=original)
        prepared = prepare_intent(service, board, base_id, intent)
        assert "terminal_ids" not in original[0]["payload"]
        preview = service.preview(board, base_id, prepared)[0]
        assert to_payload(preview) == to_payload(service.preview(board, base_id, prepared)[0])
        terminal_ids = set(prepared[0]["payload"]["terminal_ids"].values())
        revision, run, _ = service.stage_commit(board, base_id, commit_id, prepared)
        rolled_revision, rolled_run = revision.revision_id, run.validation_run_id
        db.get(Project, uuid.UUID(project["project_id"])).description = "Must roll back"
        db.flush()
        assert db.scalar(select(func.count()).select_from(PcbBoardArchiveJob).where(PcbBoardArchiveJob.board_revision_id == rolled_revision)) == 1
        # A genuinely independent connection must see neither the staged head,
        # revision, validation, archival work nor the companion metadata change.
        with SessionLocal() as observer:
            assert observer.get(PcbBoard, board_id).current_revision == 1
            assert observer.get(PcbBoardRevision, rolled_revision) is None
            assert observer.get(ValidationRun, rolled_run) is None
            assert observer.scalar(select(func.count()).select_from(PcbBoardArchiveJob).where(PcbBoardArchiveJob.board_revision_id == rolled_revision)) == 0
            assert observer.get(Project, uuid.UUID(project["project_id"])).description == "Before transaction"
        db.rollback()
    with SessionLocal() as db:
        assert db.get(PcbBoardRevision, rolled_revision) is None
        assert db.get(ValidationRun, rolled_run) is None
        assert db.scalar(select(func.count()).select_from(PcbBoardArchiveJob).where(PcbBoardArchiveJob.board_revision_id == rolled_revision)) == 0
        service = PcbService(db); board = service.board_for_owner(board_id, user_id)
        assert board.current_revision == 1
        assert db.get(Project, uuid.UUID(project["project_id"])).description == "Before transaction"
        revision, run, _ = service.stage_commit(board, base_id, commit_id, prepared)
        committed_revision = revision.revision_id
        expected = to_payload(preview); expected["revision"] = 2
        assert revision.canonical_payload == expected
        db.get(Project, uuid.UUID(project["project_id"])).description = "Committed together"
        db.commit()
    current = api.request(f"/boards/{board_id}", token=owner)
    assert current["revision_id"] == str(committed_revision)
    assert {item["id"] for item in current["board"]["terminals"]} == terminal_ids
    duplicate = api.request(f"/boards/{board_id}/commits", {"base_revision_id":str(base_id), "client_commit_id":str(commit_id), "operations":prepared}, owner, 201)
    assert duplicate["revision_id"] == str(committed_revision)
    with SessionLocal() as db:
        assert db.get(Project, uuid.UUID(project["project_id"])).description == "Committed together"
        assert db.scalar(select(func.count()).select_from(PcbBoardRevision).where(PcbBoardRevision.board_id == board_id)) == 2
        assert db.scalar(select(func.count()).select_from(ValidationRun).where(ValidationRun.board_revision_id == committed_revision)) == 1
        assert db.scalar(select(func.count()).select_from(PcbBoardArchiveJob).where(PcbBoardArchiveJob.board_revision_id == committed_revision)) == 1
    return {"verification":"passed", "board_id":str(board_id), "base_revision_id":str(base_id), "committed_revision_id":str(committed_revision), "typed_intent_prepared":True, "stable_preview_and_commit_ids":True, "staged_work_private_until_commit":True, "revision_validation_outbox_rolled_back":True, "companion_metadata_atomic":True, "duplicate_commit_reused":True, "inference_used":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    result = verify()
    if args.browser:
        root = Path(__file__).resolve().parents[2]
        allowed = {"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
        environment = {key:value for key,value in os.environ.items() if key.upper() in allowed}
        environment["PLAYWRIGHT_JSON_OUTPUT_NAME"] = str(root/"client/test-results/board-transactions-report.json")
        node = shutil.which("node"); assert node, "Node and Chrome are required"
        workflows = ["settings persist and a net survives editor save and reload", "project catalog placement previews and saves the same versioned component", "component actions work without keyboard shortcuts and survive save", "a rebased create-and-rename batch remains undoable after save"]
        run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/editor-workflow.spec.ts","--grep","|".join(workflows),"--workers=1","--output=test-results/board-transactions-runtime","--reporter=line,json"], cwd=root/"client", env=environment, timeout=360)
        report = json.loads((root/"client/test-results/board-transactions-report.json").read_bytes())
        assert report["stats"]["expected"] == len(workflows) and report["stats"]["unexpected"] == 0 and report["stats"]["skipped"] == 0
        result["real_editor_workflows"] = len(workflows)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
