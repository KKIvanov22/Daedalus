"""Real owned job/SQL/S3/browser gateway checks; no model invocation.

Pauses only an initially idle local document worker for deterministic lifecycle
faults and always restores it. All mutated data belongs to newly created users.
"""
import argparse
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
from storage_privacy_audit import anonymous_read_rejected, bucket_public_access
from server.assistant.document_config import DocumentSettings
from server.assistant.document_store import CreateDocumentRequest, DocumentStore, now
from server.database import SessionLocal
from server.models import DatasheetDailyUsage, DatasheetJob


def verify_private_archive(document_id):
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    from botocore.exceptions import ClientError
    from server.core.config import settings
    from server.services.object_storage import S3ObjectStorage

    with SessionLocal() as db:
        saved = db.get(DatasheetJob, uuid.UUID(str(document_id)))
        assert saved is not None and saved.storage_status == "uploaded" and saved.pending_payload is None
        key, size, sha = saved.object_key, saved.size_bytes, saved.sha256
    storage = S3ObjectStorage()
    payload = storage.get(key=key, max_bytes=size)
    assert len(payload) == size and hashlib.sha256(payload).hexdigest() == sha
    anonymous = boto3.client("s3", endpoint_url=storage._client.meta.endpoint_url, region_name=settings.s3_region,
                             config=Config(signature_version=UNSIGNED, s3={"addressing_style": settings.s3_addressing_style}, retries={"max_attempts": 0}, connect_timeout=5, read_timeout=5))
    try:
        response = anonymous.get_object(Bucket=storage.bucket, Key=key)
    except ClientError as error:
        assert anonymous_read_rejected(error.response), "The storage response did not establish an authentication rejection"
    else:
        response["Body"].close()
        raise AssertionError("The owned PDF was readable from object storage without credentials")
    finally:
        anonymous.close()
    privacy = bucket_public_access(storage._client.meta.endpoint_url, storage.bucket)
    assert privacy["status"] != "public_domains_enabled", "Public R2 bucket domains are enabled"
    return {"anonymous_s3_api_read": "rejected", "bucket_domains": privacy}


def browser_check(root, fixture, *, library=False):
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HOME", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMFILES(X86)"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    name = "document-library-"+fixture["phase"] if library else "document-gateway"
    env.update({"PCB_E2E_DOCUMENT_LIBRARY" if library else "PCB_E2E_DOCUMENT_GATEWAY": json.dumps(fixture), "PLAYWRIGHT_JSON_OUTPUT_NAME": f"test-results/{name}-report.json"})
    node = shutil.which("node")
    assert node, "Node and Chrome are required"
    run_browser([node, "node_modules/@playwright/test/cli.js", "test", "e2e/assistant-document-library.spec.ts" if library else "e2e/assistant-document-gateway.spec.ts", "--workers=1", f"--output=test-results/{name}-runtime", "--reporter=line,json"], cwd=root/"client", env=env, timeout=210)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--browser-library", action="store_true", help="Verify queued cancellation/retry and real PDF retrieval through the product UI")
    parser.add_argument("--require-private-bucket", action="store_true", help="Fail unless authoritative public-domain settings are verified disabled")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    compose = ["docker", "compose", "-f", str(root/"compose.yaml")]
    api = Api()
    name, password = "datasheet_qa_"+uuid.uuid4().hex[:12], secrets.token_urlsafe(32)
    email = name+"@example.com"
    owner = api.request("/auth/register", {"username": name, "email": email, "password": password, "display_name": "Datasheet lifecycle QA"}, expected=201)["access_token"]
    foreign = api.register()
    uid = uuid.UUID(api.request("/auth/me", token=owner)["user_id"])
    fid = uuid.UUID(api.request("/auth/me", token=foreign)["user_id"])

    def fixture(token):
        project = api.request("/projects", {"name": "Datasheet lifecycle QA"}, token, 201)
        board = api.request(f"/projects/{project['project_id']}/boards", {"name": "Owned document library", "width_nm": 60000000, "height_nm": 40000000}, token, 201)
        return project["project_id"], board["board_id"]

    project_id, board_id = fixture(owner)
    _, foreign_board = fixture(foreign)
    path = f"/assistant/boards/{board_id}/documents"
    registry = api.request(f"/assistant/boards/{board_id}/document-sources", token=owner)
    assert registry["ready"] and args.source_id in {row["source_id"] for row in registry["sources"]}
    api.request(f"/assistant/boards/{board_id}/document-sources", token=foreign, expected=404)
    api.request(path, expected=401)

    def body():
        return {"client_request_id": str(uuid.uuid4()), "source_id": args.source_id, "url": args.url}

    def submit(values=None, *, expected=202):
        return api.request(path, values or body(), owner, expected)

    def cancel(job):
        return api.request(f"/assistant/documents/{job['document_id']}/cancel", {}, owner)

    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(DatasheetJob).where(DatasheetJob.status.in_(("pending", "running")))):
            raise SystemExit("Refusing to pause an active document workload")
    container = subprocess.check_output([*compose, "ps", "-q", "document-worker"], cwd=root, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{12,64}", container):
        raise SystemExit("Expected one local document worker")

    def state():
        return json.loads(subprocess.check_output(["docker", "inspect", "--format", "{{json .State}}", container], text=True))

    initial = state()
    if not initial["Running"] or initial["Paused"]:
        raise SystemExit("The document worker must initially be running and unpaused")
    try:
        subprocess.run([*compose, "pause", "document-worker"], cwd=root, check=True, timeout=30)
        assert state()["Paused"]
        request = body()
        first = submit(request)
        assert submit(request)["document_id"] == first["document_id"]
        submit({**request, "url": args.url+"?different=1"}, expected=409)
        second = submit()
        submit(expected=429)
        with SessionLocal() as db:
            assert db.scalar(select(DatasheetDailyUsage.requests).where(DatasheetDailyUsage.scope == "user", DatasheetDailyUsage.scope_id == uid, DatasheetDailyUsage.day == now().date())) == 2
            assert db.scalar(select(func.sum(DatasheetJob.reserved_bytes)).where(DatasheetJob.owner_user_id == uid)) == 2*DocumentSettings().limits.document_bytes
        for job in (first, second):
            assert cancel(job)["status"] == "cancelled"
            api.request(f"/assistant/documents/{job['document_id']}/artifact", token=owner, expected=409)
        submit({**body(), "url": "https://127.0.0.1/private.pdf"}, expected=422)
        submit({**body(), "source_id": "not_configured"}, expected=422)
        same = body()
        with ThreadPoolExecutor(max_workers=3) as pool:
            duplicates = list(pool.map(lambda _: submit(same), range(3)))
        assert len({job["document_id"] for job in duplicates}) == 1
        cancel(duplicates[0])
        for suffix in ("", "/events", "/artifact"):
            api.request(f"/assistant/documents/{first['document_id']}"+suffix, token=foreign, expected=404)
        api.request(f"/assistant/documents/{first['document_id']}/cancel", {}, foreign, 404)
        foreign_job = api.request(f"/assistant/boards/{foreign_board}/documents", body(), foreign, 202)
        api.request(f"/assistant/documents/{foreign_job['document_id']}/cancel", {}, foreign)
        api.request(path+"?before="+foreign_job["document_id"], token=owner, expected=404)
        page = api.request(path+"?limit=1", token=owner)
        assert len(page["documents"]) == 1 and page["next_cursor"] and page["documents"][0]["receipt"] == {}
        older = api.request(path+"?limit=1&before="+page["next_cursor"], token=owner)
        assert older["documents"][0]["document_id"] != page["documents"][0]["document_id"]

        stale = submit()
        stale_id = uuid.UUID(stale["document_id"])
        with SessionLocal() as db:
            assert DocumentStore(db).claim(stale_id)["document_id"] == stale_id
            job = db.get(DatasheetJob, stale_id)
            job.lease_expires_at = now()-timedelta(seconds=1); db.commit()
            assert DocumentStore(db).recover_expired(stale_id) == 1
            assert not DocumentStore(db).complete(stale_id, 1, None)
        assert api.request(f"/assistant/documents/{stale_id}", token=owner)["error_code"] == "document_worker_lease_expired"
        revoked = submit()
        with SessionLocal() as db:
            assert DocumentStore(db, sources={}).claim(uuid.UUID(revoked["document_id"])) is None
        assert api.request(f"/assistant/documents/{revoked['document_id']}", token=owner)["error_code"] == "document_source_policy_changed"

        with SessionLocal() as db:
            running = DocumentStore(db).create(uuid.UUID(board_id), uid, CreateDocumentRequest.model_validate(body()))
            running_id = running.document_id
            assert DocumentStore(db).claim(running_id)["attempt"] == 1
        assert cancel({"document_id": str(running_id)})["cancel_requested"]
        with SessionLocal() as db:
            from server.assistant.document_sources import DocumentError
            try:
                DocumentStore(db).control(running_id, 1)
            except DocumentError as error:
                assert error.code == "cancelled"; db.rollback()
            else:
                raise AssertionError("A cancelled claimed attempt retained authority")
            assert DocumentStore(db).fail(running_id, 1, "cancelled")
            assert not DocumentStore(db).complete(running_id, 1, None)

        config = DocumentSettings()
        tight = config.model_copy(update={"user_storage_bytes": config.limits.document_bytes, "project_storage_bytes": config.limits.document_bytes})
        extra_project, extra_board = fixture(owner)
        with SessionLocal() as db:
            reserved = DocumentStore(db, tight).create(uuid.UUID(board_id), uid, CreateDocumentRequest.model_validate(body()))
            reserved_id = reserved.document_id
        with SessionLocal() as db:
            try:
                DocumentStore(db, tight).create(uuid.UUID(extra_board), uid, CreateDocumentRequest.model_validate(body()))
            except HTTPException as error:
                assert error.status_code == 429; db.rollback()
            else:
                raise AssertionError("User-wide storage admission raced across projects")
        with SessionLocal() as db:
            DocumentStore(db).cancel(reserved_id, uid)
            before = db.scalar(select(DatasheetDailyUsage.requests).where(DatasheetDailyUsage.scope == "user", DatasheetDailyUsage.scope_id == uid, DatasheetDailyUsage.day == now().date()))
            db.rollback()
            request = CreateDocumentRequest.model_validate(body())
            with patch.object(db, "commit", side_effect=RuntimeError("deliberate QA commit failure")):
                try:
                    DocumentStore(db).create(uuid.UUID(board_id), uid, request)
                except RuntimeError:
                    db.rollback()
                else:
                    raise AssertionError("Commit fault did not roll back")
            assert db.scalar(select(DatasheetJob.document_id).where(DatasheetJob.client_request_id == request.client_request_id)) is None
            assert db.scalar(select(DatasheetDailyUsage.requests).where(DatasheetDailyUsage.scope == "user", DatasheetDailyUsage.scope_id == uid, DatasheetDailyUsage.day == now().date())) == before
            db.rollback()
            capped = config.model_copy(update={"user_daily_requests": before})
            try:
                DocumentStore(db, capped).create(uuid.UUID(board_id), uid, CreateDocumentRequest.model_validate(body()))
            except HTTPException as error:
                assert error.status_code == 429 and error.detail["code"] == "document_daily_request_limit"; db.rollback()
            else:
                raise AssertionError("The accepted-request daily cap was ignored")
        if args.browser_library:
            browser_check(root, {"board_id": board_id, "project_id": project_id, "source_id": args.source_id, "url": args.url, "email": email, "password": password, "phase": "queued"}, library=True)
    finally:
        try:
            for token, user_id in ((owner, uid), (foreign, fid)):
                with SessionLocal() as db:
                    active = list(db.scalars(select(DatasheetJob.document_id).where(DatasheetJob.owner_user_id == user_id, DatasheetJob.status.in_(("pending", "running")))))
                for document_id in active:
                    with SessionLocal() as db:
                        job = DocumentStore(db).cancel(document_id, user_id)
                        if job.status == "running":
                            DocumentStore(db).fail(document_id, job.attempts, "cancelled")
        finally:
            subprocess.run([*compose, "unpause", "document-worker"], cwd=root, check=True, timeout=30)
            restored = state()
            assert restored["Running"] and not restored["Paused"]
            print(json.dumps({"document_worker_restored": True}))

    actual = submit()
    document_id = actual["document_id"]
    deadline = time.monotonic()+90
    while time.monotonic() < deadline:
        actual = api.request(f"/assistant/documents/{document_id}", token=owner)
        if actual["status"] not in {"pending", "running"}:
            break
        time.sleep(1)
    assert actual["status"] == "completed", {"status": actual["status"], "error": actual["error_code"]}
    receipt = actual["receipt"]
    assert receipt["status"] == "unparsed" and receipt["source_id"] == args.source_id
    payload = api.request(f"/assistant/documents/{document_id}/artifact", token=owner, binary=True)
    assert payload.startswith(b"%PDF-") and hashlib.sha256(payload).hexdigest() == receipt["sha256"] and len(payload) == receipt["size_bytes"]
    events = api.request(f"/assistant/documents/{document_id}/events?limit=2", token=owner)
    assert not events["complete"]
    replay = api.request(f"/assistant/documents/{document_id}/events?after="+str(events["events"][-1]["sequence"]), token=owner)
    audit = events["events"]+replay["events"]
    assert [row["sequence"] for row in audit] == list(range(1, len(audit)+1))
    assert [row["type"] for row in audit] == ["queued", "started", "completed"]
    deadline = time.monotonic()+90
    while actual["storage_status"] != "uploaded" and time.monotonic() < deadline:
        time.sleep(1)
        actual = api.request(f"/assistant/documents/{document_id}", token=owner)
    assert actual["storage_status"] == "uploaded", actual["storage_error"]
    assert api.request(f"/assistant/documents/{document_id}/artifact", token=owner, binary=True) == payload
    with SessionLocal() as db:
        saved = db.get(DatasheetJob, uuid.UUID(document_id))
        assert saved.reserved_bytes == 0 and saved.pending_payload is None
        assert saved.receipt == receipt
    privacy = verify_private_archive(document_id)
    if args.require_private_bucket:
        assert privacy["bucket_domains"]["status"] == "public_domains_disabled", "Bucket public-domain settings remain unverified"
    if args.browser:
        browser_check(root, {"board_id": board_id, "project_id": project_id, "document_id": document_id, "sha256": receipt["sha256"], "size_bytes": receipt["size_bytes"], "source_id": args.source_id, "email": email, "password": password})
    if args.browser_library:
        browser_check(root, {"board_id": board_id, "project_id": project_id, "source_id": args.source_id, "url": args.url, "email": email, "password": password, "phase": "completed"}, library=True)
    print(json.dumps({"verification": "passed", "board_id": board_id, "project_id": project_id, "document_id": document_id, "size_bytes": receipt["size_bytes"], "sha256": receipt["sha256"], "storage_status": actual["storage_status"], "privacy": privacy, "browser_gateway": args.browser, "browser_library": args.browser_library, "inference_used": False}, indent=2))


if __name__ == "__main__":
    main()
