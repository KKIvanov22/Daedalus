"""Real privacy API/worker/SQL checks on newly owned QA conversations.

Temporarily pauses idle local workers and restores them in finally. Claims one
real turn without executing inference to inject a vanished-provider-request
state; no model response or successful inference usage is fabricated. A real
ngspice result verifies that completed engineering records survive chat erasure.
"""
from datetime import timedelta
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import patch
import uuid

from sqlalchemy import func, select, text
from fastapi import HTTPException

from analysis_qa import Api, create_fixture
from server.assistant.analysis_store import AnalysisStore, CreateAnalysisRequest
from server.assistant.analysis_worker_store import AnalysisWorkerStore
from server.assistant.context import BoardProjection
from server.assistant.conversation_retention import RetentionStore
from server.assistant.dcp import packet
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.assistant.retention_policy import RetentionSettings, now
from server.database import SessionLocal
from server.domain.serialization import from_payload
from server.jobs.assistant_worker import claim, update
from server.models import AnalysisJob, AssistantDailyUsage, AssistantEvent, AssistantMessage, AssistantSession, AssistantToolRun, Project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vanished-solver", action="store_true", help="Exercise an actual claimed-but-vanished native attempt instead of queued native work")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    compose = ["docker", "compose", "-f", str(root/"compose.yaml")]
    api = Api()
    owner, foreign = api.register(), api.register()
    user_id = uuid.UUID(api.request("/auth/me", token=owner)["user_id"])
    fixture = create_fixture(api, owner)
    bid, rev = fixture["board_id"], fixture["rev"]
    board = api.request("/boards/"+bid, token=owner)
    policy = RetentionSettings.from_environment()
    sessions, managed = [], []
    containers = {}

    def state(service):
        return json.loads(subprocess.check_output(["docker", "inspect", "--format", "{{json .State}}", containers[service]], text=True))

    def pause(service):
        if service not in managed:
            managed.append(service)
        subprocess.run([*compose, "pause", service], cwd=root, check=True, timeout=30)
        assert state(service)["Paused"]

    def resume(service):
        if state(service)["Paused"]:
            subprocess.run([*compose, "unpause", service], cwd=root, check=True, timeout=30)
        assert state(service)["Running"] and not state(service)["Paused"]

    def create(consent=True, **extra):
        row = api.request("/assistant/sessions", {"board_id": bid, "expected_rev": rev, "provider_consent": consent, **extra}, owner, 201)
        sessions.append(uuid.UUID(row["session_id"]))
        return row

    def path(session):
        return "/assistant/sessions/"+session["session_id"]

    def enqueue(session):
        return api.request(path(session)+"/messages", {"client_request_id": str(uuid.uuid4()), "expected_rev": rev, "text": "Owned retention QA private marker "+uuid.uuid4().hex}, owner, 202)

    def process(session, policy_override=None):
        with SessionLocal() as db:
            return RetentionStore(db, policy_override or policy).process(uuid.UUID(session["session_id"]))

    with SessionLocal() as db:
        assert not db.scalar(select(func.count()).select_from(AssistantMessage).where(AssistantMessage.status.in_(("pending", "running")))), "Refuse an active inference workload"
        assert not db.scalar(select(func.count()).select_from(AnalysisJob).where(AnalysisJob.status.in_(("pending", "running")))), "Refuse an active solver workload"
    for service in ("assistant-worker", "analysis-worker", "assistant-retention-worker"):
        container = subprocess.check_output([*compose, "ps", "-q", service], cwd=root, text=True).strip()
        assert re.fullmatch(r"[a-f0-9]{12,64}", container), service
        containers[service] = container
        assert state(service)["Running"] and not state(service)["Paused"], service
    try:
        pause("assistant-worker")
        pause("assistant-retention-worker")
        before_file = root/"client/test-results/retention-migration-before.json"
        if before_file.exists():
            before_ids = set(json.loads(before_file.read_text(encoding="utf-8")))
            with SessionLocal() as db:
                preserved = {str(key) for key in db.scalars(select(AssistantSession.session_id).where(AssistantSession.retention_days.is_(None), AssistantSession.expires_at.is_(None), AssistantSession.deleted_at.is_(None)))}
                assert before_ids <= preserved
        else:
            before_ids = set()
        normal = create(False)
        assert normal["retention_days"] == policy.default_days
        with SessionLocal() as db:
            old_expiry = db.get(AssistantSession, uuid.UUID(normal["session_id"])).expires_at
        for _ in range(2):
            api.request(path(normal)+"/retention", token=owner)
        with SessionLocal() as db:
            assert db.get(AssistantSession, uuid.UUID(normal["session_id"])).expires_at == old_expiry
            # Explicit legacy fixture: model the migration's preserved NULL policy.
            row = db.get(AssistantSession, uuid.UUID(normal["session_id"]))
            row.retention_days, row.expires_at = None, None
            db.commit()
        assert process(normal) == {"skipped": 1}
        changed = api.request(path(normal)+"/retention", {"days": 1}, owner)
        assert changed["retention_days"] == 1
        for token in (None, foreign):
            api.request(path(normal)+"/retention", token=token, expected=401 if token is None else 404)
        api.request(path(normal)+"/retention", {"days": 1}, foreign, 404)
        api.request(path(normal)+"/delete", {"acknowledge": True}, foreign, 404)
        for days in (False, "1", 0, 1.5, policy.max_days+1):
            api.request(path(normal)+"/retention", {"days": days}, owner, 422)
        for acknowledge in (False, "true", 1):
            api.request(path(normal)+"/delete", {"acknowledge": acknowledge}, owner, 422)
        api.request(path(normal)+"/delete", {"acknowledge": True}, owner, 202)
        with SessionLocal() as hold:
            hold.scalar(select(Project).where(Project.project_id == uuid.UUID(fixture["project_id"])).with_for_update())
            with SessionLocal() as other:
                other.execute(text("SET LOCAL statement_timeout = '3s'"))
                assert RetentionStore(other, policy).process(uuid.UUID(normal["session_id"])) == {"skipped": 1}
        with ThreadPoolExecutor(max_workers=2) as pool:
            duplicates = list(pool.map(lambda _: process(normal), range(2)))
        assert sum(row.get("purged", 0) for row in duplicates) == 1

        expired = create()
        pending = enqueue(expired)
        with SessionLocal() as db:
            row = db.get(AssistantSession, uuid.UUID(expired["session_id"]))
            row.expires_at = now()-timedelta(seconds=1)
            db.commit()
        for suffix in ("", "/retention", "/events"):
            api.request(path(expired)+suffix, token=owner, expected=404)
        api.request(path(expired)+"/retention", {"days": 1}, owner, 404)
        assert claim() is None, "Expired pending turns must never reach inference"
        assert process(expired)["purged"] == 1
        with SessionLocal() as db:
            assert db.get(AssistantMessage, uuid.UUID(pending["message_id"])) is None

        running = create()
        queued = enqueue(running)
        mid = uuid.UUID(queued["message_id"])
        assert claim() == mid
        projection = BoardProjection(from_payload(board["board"]))
        call = SimpleNamespace(id="owned-retention-read", name="get_board_overview", arguments={})
        started = time.monotonic()
        result = ReadTools(projection, CursorCodec("owned-qa-only")).execute(ReadRequest(expected_rev=rev, tool=call.name), call_id=call.id)
        update(mid, "tool_completed", packet(result), call, round((time.monotonic()-started)*1000))
        with SessionLocal() as db:
            completed = AnalysisStore(db).create(uuid.UUID(bid), user_id, CreateAnalysisRequest(client_request_id=uuid.uuid4(), expected_rev=rev, scenario_id=uuid.UUID(fixture["scenario_id"]), run={"analysis": {"kind": "op"}}), message_id=mid)
            completed_id = str(completed.job_id)
        deadline = time.monotonic()+60
        while time.monotonic() < deadline:
            solved = api.request("/assistant/analyses/"+completed_id, token=owner)
            if solved["status"] not in {"pending", "running"}:
                break
            time.sleep(.5)
        assert solved["status"] == "completed", solved.get("error_code")
        blob = api.request("/assistant/analyses/"+completed_id+"/artifact", token=owner, binary=True)
        json.loads(gzip.decompress(blob))
        artifact_sha = hashlib.sha256(blob).hexdigest()
        pause("analysis-worker")
        with SessionLocal() as db:
            run = {"analysis": {"kind": "tran", "step_s": .00001, "stop_s": .001}} if args.vanished_solver else {"analysis": {"kind": "op"}}
            unfinished = AnalysisStore(db).create(uuid.UUID(bid), user_id, CreateAnalysisRequest(client_request_id=uuid.uuid4(), expected_rev=rev, scenario_id=uuid.UUID(fixture["scenario_id"]), run=run), message_id=mid)
            unfinished_id = unfinished.job_id
            reservation = db.get(AssistantMessage, mid).reserved_tokens
            if args.vanished_solver:
                identity = {key: solved["summary"]["provenance"][key] for key in ("executable_sha256", "engine_sha256", "version_output")}
                claimed = AnalysisWorkerStore(db).claim(identity, job_id=unfinished_id)
                assert claimed and not claimed["cache_hit"] and claimed["attempt"] == 1
        # Fault injection: the real controller can vanish after marking a request
        # in flight but before usage is recoverable. No paid request is sent here.
        update(mid, "provider_started", {"step": 1})
        deleted = api.request(path(running)+"/delete", {"acknowledge": True}, owner, 202)
        assert deleted["status"] == "deletion_requested"
        assert api.request(path(running)+"/delete", {"acknowledge": True}, owner, 202) == deleted
        assert process(running)["pending"] == 1
        with SessionLocal() as db:
            assert db.get(AssistantMessage, mid).reserved_tokens == reservation
            job = db.get(AnalysisJob, unfinished_id)
            if args.vanished_solver:
                assert job.status == "running" and job.cancel_requested and job.attempts == 1 and job.reserved_seconds > 0
                job.lease_expires_at = now()-timedelta(seconds=1)
            else:
                assert job.status == "cancelled" and job.attempts == 0 and job.reserved_seconds == 0
            row = db.get(AssistantSession, uuid.UUID(running["session_id"]))
            row.cleanup_after = now()-timedelta(seconds=1)
            db.get(AssistantMessage, mid).lease_expires_at = now()-timedelta(seconds=1)
            db.commit()
        assert process(running)["purged"] == 1
        with SessionLocal() as db:
            assert db.get(AssistantMessage, mid) is None
            assert not db.scalar(select(func.count()).select_from(AssistantToolRun).where(AssistantToolRun.message_id == mid))
            assert not db.scalar(select(func.count()).select_from(AssistantEvent).where(AssistantEvent.session_id == uuid.UUID(running["session_id"])))
            usage = db.scalar(select(AssistantDailyUsage).where(AssistantDailyUsage.scope == "user", AssistantDailyUsage.scope_id == user_id))
            assert usage.reserved_tokens == 0 and usage.used_tokens == reservation
            assert db.get(AnalysisJob, uuid.UUID(completed_id)).assistant_message_id is None
            assert db.get(AnalysisJob, unfinished_id).assistant_message_id is None
            assert db.get(AnalysisJob, unfinished_id).reserved_seconds == 0
            if args.vanished_solver:
                assert db.get(AnalysisJob, unfinished_id).uncertain_seconds > 0
        retained = api.request("/assistant/analyses/"+completed_id, token=owner)
        if args.vanished_solver:
            with SessionLocal() as db:
                accepted = AnalysisWorkerStore(db).complete(unfinished_id, 1, payload=blob, uncompressed_bytes=len(gzip.decompress(blob)), sha256=artifact_sha, summary=solved["summary"], compute_ms=0)
                assert not accepted
                job = db.get(AnalysisJob, unfinished_id)
                assert job.status == "cancelled" and job.artifact_id is None and job.reserved_seconds == 0
        assert retained["summary"] == solved["summary"] and retained["artifact_available"]
        assert hashlib.sha256(api.request("/assistant/analyses/"+completed_id+"/artifact", token=owner, binary=True)).hexdigest() == artifact_sha
        api.request(f"/assistant/boards/{bid}/scenarios/{fixture['scenario_id']}?expected_rev={rev}", token=owner)

        batch = create()
        batch_ids = []
        for _ in range(3):
            message = enqueue(batch)
            batch_ids.append(uuid.UUID(message["message_id"]))
            api.request(path(batch)+"/cancel", {}, owner)
        api.request(path(batch)+"/delete", {"acknowledge": True}, owner, 202)
        small = policy.model_copy(update={"message_batch": 1})
        with SessionLocal() as db:
            with patch.object(db, "commit", side_effect=RuntimeError("owned rollback injection")):
                try:
                    RetentionStore(db, small).process(uuid.UUID(batch["session_id"]))
                except RuntimeError:
                    db.rollback()
                else:
                    raise AssertionError("The erasure commit fault was not exercised")
        with SessionLocal() as db:
            assert db.scalar(select(func.count()).select_from(AssistantMessage).where(AssistantMessage.message_id.in_(batch_ids))) == 3
        for index in range(3):
            result = process(batch, small)
            assert result["messages_deleted"] == 1 and result["purged"] == int(index == 2)
            if index < 2:
                time.sleep(1.05)
        custom = create(False, retention_days=2)
        assert custom["retention_days"] == 2
        automatic = create(False)
        api.request(path(automatic)+"/delete", {"acknowledge": True}, owner, 202)
        with SessionLocal() as db:
            assert db.get(AssistantSession, uuid.UUID(automatic["session_id"])) is not None
        resume("assistant-retention-worker")
        deadline = time.monotonic()+45
        while time.monotonic() < deadline:
            with SessionLocal() as db:
                if db.get(AssistantSession, uuid.UUID(automatic["session_id"])) is None:
                    break
            time.sleep(.5)
        else:
            raise AssertionError("The real retention worker did not erase its durable deletion request")
        print(json.dumps({"status": "passed", "board_id": bid, "preserved_legacy_conversations": len(before_ids), "parent_lock_and_duplicate_sweeps": "passed", "expired_pending_erasure": "passed", "vanished_request_quota_settlement": "conservative_estimate_only", "completed_native_analysis_retained": completed_id, "cancelled_unfinished_analysis": str(unfinished_id), "unfinished_analysis_state": "claimed_then_vanished" if args.vanished_solver else "queued", "late_native_completion_rejected": args.vanished_solver, "actual_trace_erasure": "passed", "batch_bound_and_rollback": "passed", "background_worker_erasure": "passed"}, indent=2))
    finally:
        # Only this verifier's authenticated QA identities are eligible here.
        try:
            for session_id in sessions:
                try:
                    with SessionLocal() as db:
                        RetentionStore(db, policy).request_deletion(session_id, user_id)
                except HTTPException as error:
                    if error.status_code != 404:
                        raise
        finally:
            restoration_errors = []
            for service in reversed(managed):
                try:
                    resume(service)
                except Exception as error:
                    restoration_errors.append((service, type(error).__name__))
            if restoration_errors:
                raise RuntimeError("Worker restoration failed: "+str(restoration_errors))
            print(json.dumps({"managed_workers_restored": managed}))


if __name__ == "__main__":
    main()
