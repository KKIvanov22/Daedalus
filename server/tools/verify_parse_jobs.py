"""Actual owned PDF -> SQL job -> isolated parser -> bounded page/browser QA.

Only fresh QA records are mutated. Pauses an idle parser for explicit lifecycle
fault injection, never fabricates PDF/text output, and always restores it.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time
from unittest.mock import patch
import uuid

from browser_qa import run_browser

from fastapi import HTTPException
from sqlalchemy import func, select

from analysis_qa import Api
from server.assistant.document_parse_models import ParsedDocument
from server.assistant.document_sources import DocumentError
from server.assistant.document_store import now
from server.assistant.parse_job_config import ParseJobSettings
from server.assistant.parse_job_store import CreateParseRequest, ParseJobStore
from server.database import SessionLocal
from server.models import DatasheetJob, DatasheetParseDailyUsage, DatasheetParseJob, DatasheetParsedPage


def browser_check(root, fixture):
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HOME", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMFILES(X86)"}
    environment = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    phase = fixture["phase"]
    report = root/f"client/test-results/parse-jobs-{phase}-report.json"
    environment.update(PCB_E2E_PARSE_JOBS=json.dumps(fixture), PLAYWRIGHT_JSON_OUTPUT_NAME=str(report))
    node = shutil.which("node")
    assert node, "Node and Chrome are required for browser verification"
    run_browser([node, "node_modules/@playwright/test/cli.js", "test", "e2e/assistant-document-parses.spec.ts", "--workers=1", f"--output=test-results/parse-jobs-{phase}-runtime", "--reporter=line,json"], cwd=root/"client", env=environment, timeout=210)
    data = json.loads(report.read_text(encoding="utf-8"))
    for suite in data["suites"]:
        for spec in suite["specs"]:
            for case in spec["tests"]:
                for result in case["results"]:
                    for attachment in result.get("attachments", []):
                        if attachment["name"] == f"document-parse-{phase}":
                            return json.loads(base64.b64decode(attachment["body"])) if attachment.get("body") else json.loads(Path(attachment["path"]).read_bytes())
    raise AssertionError("Browser did not attach its actual verification identity")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    compose = ["docker", "compose", "-f", str(root/"compose.yaml")]
    api = Api()
    name, password = "parse_qa_"+uuid.uuid4().hex[:14], secrets.token_urlsafe(32)
    email = name+"@example.com"
    owner = api.request("/auth/register", {"username": name, "email": email, "password": password, "display_name": "Owned page extraction QA"}, expected=201)["access_token"]
    foreign = api.register()
    uid = uuid.UUID(api.request("/auth/me", token=owner)["user_id"])

    def fixture():
        project = api.request("/projects", {"name": "Page extraction lifecycle QA"}, owner, 201)
        board = api.request(f"/projects/{project['project_id']}/boards", {"name": "Retained PDF page review", "width_nm": 60000000, "height_nm": 40000000}, owner, 201)
        doc = api.request(f"/assistant/boards/{board['board_id']}/documents", {"client_request_id": str(uuid.uuid4()), "source_id": args.source_id, "url": args.url}, owner, 202)
        deadline = time.monotonic()+120
        while time.monotonic() < deadline:
            doc = api.request(f"/assistant/documents/{doc['document_id']}", token=owner)
            if doc["status"] not in {"pending", "running"} and doc["storage_status"] == "uploaded":
                break
            assert doc["status"] not in {"failed", "cancelled"}, doc["error_code"]
            time.sleep(1)
        assert doc["status"] == "completed" and doc["storage_status"] == "uploaded", doc["storage_error"]
        with SessionLocal() as db:
            assert db.get(DatasheetJob, uuid.UUID(doc["document_id"])).pending_payload is None
        return project["project_id"], board["board_id"], doc

    project_id, board_id, document = fixture()
    _, _, second_document = fixture()
    document_id = document["document_id"]
    path = f"/assistant/documents/{document_id}/parses"
    browser_fixture = {"board_id": board_id, "project_id": project_id, "document_id": document_id, "email": email, "password": password}

    def body(pages=None):
        return {"client_request_id": str(uuid.uuid4()), "pages": pages}

    def submit(values=None, expected=202):
        return api.request(path, values or body(), owner, expected)

    def get(parse_id, suffix="", token=owner, expected=200):
        return api.request(f"/assistant/document-parses/{parse_id}"+suffix, token=token, expected=expected)

    def cancel(parse_id):
        return api.request(f"/assistant/document-parses/{parse_id}/cancel", {}, owner)

    api.request(path, expected=401)
    api.request(path, token=foreign, expected=404)
    api.request(path, body(), foreign, 404)
    submit({**body(), "pages": [1, 1]}, 422)
    submit({**body(), "pdf_sha256": "0"*64}, 422)
    with SessionLocal() as db:
        assert not db.scalar(select(func.count()).select_from(DatasheetParseJob).where(DatasheetParseJob.status.in_(("pending", "running")))), "Refusing to pause an active parser workload"
    container = subprocess.check_output([*compose, "ps", "-q", "document-parse-worker"], cwd=root, text=True).strip()
    assert re.fullmatch(r"[a-f0-9]{12,64}", container), "Expected one local parser controller"

    def state():
        return json.loads(subprocess.check_output(["docker", "inspect", "--format", "{{json .State}}", container], text=True))

    assert state()["Running"] and not state()["Paused"]
    queued_browser = None
    try:
        subprocess.run([*compose, "pause", "document-parse-worker"], cwd=root, check=True, timeout=30)
        assert state()["Paused"]
        intent = body()
        with ThreadPoolExecutor(max_workers=3) as executor:
            concurrent = list(executor.map(lambda _: submit(intent), range(3)))
        first = concurrent[0]["parse_id"]
        assert {job["parse_id"] for job in concurrent} == {first}
        submit({**intent, "pages": [1]}, 409)
        assert submit(expected=429)["detail"]["code"] == "parse_capacity_exceeded"
        with SessionLocal() as db:
            assert db.scalar(select(DatasheetParseDailyUsage.requests).where(DatasheetParseDailyUsage.scope == "user", DatasheetParseDailyUsage.scope_id == uid, DatasheetParseDailyUsage.day == now().date())) == 1
            assert db.get(DatasheetParseJob, uuid.UUID(first)).reserved_bytes == ParseJobSettings().limits.output_bytes
        for suffix in ("", "/events", "/pages", "/pages/1"):
            get(first, suffix, foreign, 404)
        api.request(f"/assistant/document-parses/{first}/cancel", {}, foreign, 404)
        assert cancel(first)["status"] == "cancelled"
        get(first, "/pages", expected=409)

        expired = submit()["parse_id"]
        with SessionLocal() as db:
            store = ParseJobStore(db)
            assert store.claim(uuid.UUID(expired))["attempt"] == 1
            db.get(DatasheetParseJob, uuid.UUID(expired)).lease_expires_at = now()-timedelta(seconds=1); db.commit()
            assert store.recover_expired(uuid.UUID(expired)) == 1
            assert not store.complete(uuid.UUID(expired), 1, None, None)
        assert get(expired)["error_code"] == "parse_worker_lease_expired"
        running = submit()["parse_id"]
        with SessionLocal() as db:
            assert ParseJobStore(db).claim(uuid.UUID(running))["attempt"] == 1
        assert cancel(running)["cancel_requested"]
        with SessionLocal() as db:
            try:
                ParseJobStore(db).control(uuid.UUID(running), 1)
            except DocumentError as error:
                assert error.code == "cancelled"; db.rollback()
            else:
                raise AssertionError("Cancelled attempt retained authority")
            assert ParseJobStore(db).fail(uuid.UUID(running), 1, "cancelled")
            assert not ParseJobStore(db).complete(uuid.UUID(running), 1, None, None)
        changed = submit()["parse_id"]
        with SessionLocal() as db, patch("server.assistant.parse_job_store.parser_digest", return_value="f"*64):
            assert ParseJobStore(db).claim(uuid.UUID(changed)) is None
        assert get(changed)["error_code"] == "parse_parser_changed"

        config = ParseJobSettings()
        tight = config.model_copy(update={"user_active_jobs": 2, "project_active_jobs": 2, "user_storage_bytes": config.limits.output_bytes})
        with SessionLocal() as db:
            reserved = ParseJobStore(db, tight).create(uuid.UUID(document_id), uid, CreateParseRequest.model_validate(body()))
            reserved_id = reserved.parse_id
        with SessionLocal() as db:
            try:
                ParseJobStore(db, tight).create(uuid.UUID(second_document["document_id"]), uid, CreateParseRequest.model_validate(body()))
            except HTTPException as error:
                assert error.status_code == 429 and error.detail["scope"] == "user"; db.rollback()
            else:
                raise AssertionError("User-wide reservation was ignored across projects")
        cancel(str(reserved_id))
        with SessionLocal() as db:
            before = db.scalar(select(DatasheetParseDailyUsage.requests).where(DatasheetParseDailyUsage.scope == "user", DatasheetParseDailyUsage.scope_id == uid, DatasheetParseDailyUsage.day == now().date()))
            db.rollback()
            request = CreateParseRequest.model_validate(body())
            with patch.object(db, "commit", side_effect=RuntimeError("deliberate QA commit failure")):
                try:
                    ParseJobStore(db).create(uuid.UUID(document_id), uid, request)
                except RuntimeError:
                    db.rollback()
                else:
                    raise AssertionError("Commit fault did not roll back")
            assert db.scalar(select(DatasheetParseJob.parse_id).where(DatasheetParseJob.client_request_id == request.client_request_id)) is None
            assert db.scalar(select(DatasheetParseDailyUsage.requests).where(DatasheetParseDailyUsage.scope == "user", DatasheetParseDailyUsage.scope_id == uid, DatasheetParseDailyUsage.day == now().date())) == before
            db.rollback()
            try:
                ParseJobStore(db, config.model_copy(update={"user_daily_requests": before})).create(uuid.UUID(document_id), uid, CreateParseRequest.model_validate(body()))
            except HTTPException as error:
                assert error.status_code == 429 and error.detail["code"] == "parse_daily_request_limit"; db.rollback()
            else:
                raise AssertionError("Daily accepted-request cap was ignored")
        page = api.request(path+"?limit=1", token=owner)
        assert page["next_cursor"] and len(page["parses"]) == 1
        assert api.request(path+"?limit=1&before="+page["next_cursor"], token=owner)["parses"][0]["parse_id"] != page["parses"][0]["parse_id"]
        api.request(f"/assistant/documents/{second_document['document_id']}/parses?before={first}", token=owner, expected=404)
        if args.browser:
            queued_browser = browser_check(root, {**browser_fixture, "phase": "queued"})
            with SessionLocal() as db:
                queued = db.get(DatasheetParseJob, uuid.UUID(queued_browser["parse_id"]))
                assert queued.status == "cancelled" and queued.reserved_bytes == 0
    finally:
        try:
            with SessionLocal() as db:
                active = list(db.scalars(select(DatasheetParseJob.parse_id).where(DatasheetParseJob.owner_user_id == uid, DatasheetParseJob.status.in_(("pending", "running")))))
            for parse_id in active:
                with SessionLocal() as db:
                    store = ParseJobStore(db); job = store.cancel(parse_id, uid)
                    if job.status == "running":
                        store.fail(parse_id, job.attempts, "cancelled")
        finally:
            subprocess.run([*compose, "unpause", "document-parse-worker"], cwd=root, check=True, timeout=30)
            assert state()["Running"] and not state()["Paused"]
            print(json.dumps({"parser_worker_restored": True}), flush=True)

    actual = submit()
    parse_id = actual["parse_id"]
    deadline = time.monotonic()+120
    while time.monotonic() < deadline:
        actual = get(parse_id)
        if actual["status"] not in {"pending", "running"}:
            break
        time.sleep(1)
    assert actual["status"] == "completed", actual["error_code"]
    assert actual["pdf_sha256"] == document["sha256"]
    metadata, after = [], 0
    while True:
        listing = get(parse_id, f"/pages?after={after}&limit=20")
        metadata.extend(listing["pages"])
        if listing["next_after"] is None:
            break
        after = listing["next_after"]
    full_pages = []
    for index, page in enumerate(metadata):
        chunks, offset = [], 0
        while True:
            limit = 19 if index == 0 and offset == 0 else 8000
            window = get(parse_id, f"/pages/{page['page']}?offset={offset}&limit={limit}")
            assert window["pdf_sha256"] == actual["pdf_sha256"] and len(window["text"]) <= limit
            assert hashlib.sha256(window["text"].encode()).hexdigest() == window["window_sha256"]
            chunks.append(window["text"])
            if window["next_offset"] is None:
                break
            assert window["next_offset"] > offset
            offset = window["next_offset"]
        text = "".join(chunks)
        assert hashlib.sha256(text.encode()).hexdigest() == page["text_sha256"] and len(text) == page["text_chars"]
        full_pages.append({key: value for key, value in {**page, "text": text}.items() if key != "text_chars"})
    summary = dict(actual["summary"]); summary.pop("selected_pages"); summary["schema"] = summary.pop("text_schema")
    record = ParsedDocument.model_validate_json(json.dumps({**summary, "pages": full_pages}))
    raw = record.model_dump_json(by_alias=True).encode()
    assert hashlib.sha256(raw).hexdigest() == actual["result_sha256"] and len(raw) == actual["stored_bytes"]
    assert record.status == "extracted", "Choose a PDF with actual extractable text for browser verification"
    get(parse_id, "/pages/1?offset=200001", expected=422)
    get(parse_id, "/pages/1?limit=16001", expected=422)
    first_text = next(page for page in metadata if page["status"] == "extracted")
    get(parse_id, f"/pages/{first_text['page']}?offset={first_text['text_chars']+1}", expected=416)
    with SessionLocal() as db:
        assert db.get(DatasheetParseJob, uuid.UUID(parse_id)).reserved_bytes == 0
        assert db.scalar(select(func.count()).select_from(DatasheetParsedPage).where(DatasheetParsedPage.parse_id == uuid.UUID(parse_id))) == len(metadata)
    events = get(parse_id, "/events?limit=2")
    assert not events["complete"]
    assert get(parse_id, "/events?after=2")["events"][0]["type"] == "completed"
    completed_browser = browser_check(root, {**browser_fixture, "phase": "completed", "pdf_sha256": record.pdf_sha256, "first_text_page": first_text["page"], "first_text_sha256": first_text["text_sha256"], "later_page": metadata[20]["page"] if len(metadata) > 20 else None}) if args.browser else None
    print(json.dumps({"verification": "passed", "board_id": board_id, "project_id": project_id, "document_id": document_id, "parse_id": parse_id, "pdf_sha256": record.pdf_sha256, "result_sha256": actual["result_sha256"], "pages": len(metadata), "text_chars": sum(page["text_chars"] for page in metadata), "browser_queued": queued_browser, "browser_completed": completed_browser, "inference_used": False, "specifications_verified": False}, indent=2))


if __name__ == "__main__":
    main()
