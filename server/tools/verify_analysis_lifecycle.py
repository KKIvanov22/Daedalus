"""Fault-inject only owned QA jobs; stop/restart the local solver worker.

Checks real concurrent HTTP submissions, cancellation, cascaded quota release,
expired leases and stale-attempt fencing. Recovery's final solve is real ngspice.
Refuses to interrupt jobs owned by other users, and restores the worker in finally.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from server.assistant.analysis_store import now
from server.assistant.analysis_config import AnalysisSettings
from server.assistant.analysis_worker_store import AnalysisWorkerStore
from server.database import SessionLocal, engine
from server.models import AnalysisArtifact, AnalysisDailyUsage, AnalysisJob
from analysis_qa import Api, create_fixture, submission


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    api = Api(args.base_url)
    config = AnalysisSettings.from_environment()
    assert config.user_active_jobs == 2 and config.project_active_jobs >= 2, "Lifecycle fixture requires the documented two-slot user policy"
    reservation = (config.limits.wall_seconds+2)*config.max_attempts
    owner = api.register()
    first, other = create_fixture(api, owner), create_fixture(api, owner)

    def post(fixture, body, expected=202, with_status=False):
        return api.request(f"/assistant/boards/{fixture['board_id']}/analyses", body, owner, expected, with_status=with_status)

    def wait(job):
        deadline = time.monotonic()+120
        while time.monotonic() < deadline:
            result = api.request("/assistant/analyses/"+job["job_id"], token=owner)
            if result["status"] not in {"pending", "running"}:
                assert result["status"] == "completed", (result["status"], result["error_code"])
                return result
            time.sleep(1)
        raise AssertionError("Recovery did not complete")

    baseline = wait(post(first, submission(first, {"kind": "op"})))
    identity = {key: baseline["summary"]["provenance"][key] for key in ("executable_sha256", "engine_sha256", "version_output")}
    raw = api.request("/assistant/analyses/"+baseline["job_id"]+"/artifact", token=owner, binary=True)
    with SessionLocal() as db:
        user_id = db.get(AnalysisJob, uuid.UUID(baseline["job_id"])).owner_user_id
        active = db.scalar(select(func.count()).select_from(AnalysisJob).where(AnalysisJob.status.in_(("pending", "running")), AnalysisJob.owner_user_id != user_id))
        assert active == 0, "Other users have active jobs; do not interrupt their worker"

    def reserved():
        with SessionLocal() as db:
            return int(db.scalar(select(func.coalesce(func.sum(AnalysisDailyUsage.reserved_seconds), 0)).where(AnalysisDailyUsage.scope == "user", AnalysisDailyUsage.scope_id == user_id)))

    root = Path(__file__).resolve().parents[2]
    stopped = False
    recovery = None
    try:
        stopped = True
        subprocess.run(["docker", "compose", "stop", "analysis-worker"], cwd=root, capture_output=True, check=True, timeout=40)
        pending = post(first, submission(first, {"kind": "dc", "source_component_id": first["parts"]["V1"], "start": 0, "stop": 6, "step": 1}))
        assert pending["status"] == "pending"
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(post, fixture, submission(fixture, {"kind": "op"}), (202, 429), True) for fixture in (first, other)]
            results = [future.result() for future in futures]
        assert sorted(status for status, _ in results) == [202, 429], results
        second = next(job for status, job in results if status == 202)
        assert reserved() == 2*reservation, reserved()
        for job in (pending, second):
            cancelled = api.request("/assistant/analyses/"+job["job_id"]+"/cancel", {}, owner)
            assert cancelled["status"] == "cancelled"
        assert reserved() == 0
        # Concurrent replay of one request creates and reserves exactly once.
        same = submission(first, {"kind": "op"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [future.result() for future in [pool.submit(post, first, same), pool.submit(post, first, same)]]
        assert results[0]["job_id"] == results[1]["job_id"] and reserved() == reservation
        api.request("/assistant/analyses/"+results[0]["job_id"]+"/cancel", {}, owner)
        assert reserved() == 0
        # Cascading a board deletion must not strand pending reservations.
        deleted_job = post(other, submission(other, {"kind": "op"}))
        assert reserved() == reservation
        api.request("/boards/"+other["board_id"], token=owner, method="DELETE", expected=202)
        assert reserved() == 0
        with SessionLocal() as db:
            assert db.get(AnalysisJob, uuid.UUID(deleted_job["job_id"])) is None
        project_fixture = create_fixture(api, owner)
        project_job = post(project_fixture, submission(project_fixture, {"kind": "op"}))
        assert reserved() == reservation
        api.request("/projects/"+project_fixture["project_id"], token=owner, method="DELETE", expected=204)
        assert reserved() == 0
        with SessionLocal() as db:
            assert db.get(AnalysisJob, uuid.UUID(project_job["job_id"])) is None
        recovery = post(first, submission(first, {"kind": "dc", "source_component_id": first["parts"]["V1"], "start": 0, "stop": 7, "step": 1}))
        with SessionLocal() as db:
            store = AnalysisWorkerStore(db)
            claim = store.claim(identity, job_id=uuid.UUID(recovery["job_id"]))
            assert str(claim["job_id"]) == recovery["job_id"] and claim["attempt"] == 1 and not claim["cache_hit"]
            job = db.get(AnalysisJob, claim["job_id"])
            job.lease_expires_at = now()-timedelta(seconds=1)
            db.commit()
            assert store.recover_expired()
            db.refresh(job)
            assert job.status == "pending" and job.uncertain_seconds == config.limits.wall_seconds+2 and job.compute_milliseconds == 0
            job.available_at = now()
            db.commit()
        # Simulate a newer attempt inside a rolled-back transaction. A stale
        # completion must be fenced even when carrying a real prior artifact.
        with engine.connect() as connection:
            transaction = connection.begin()
            connection.execute(update(AnalysisJob).where(AnalysisJob.job_id == uuid.UUID(recovery["job_id"])).values(status="running", attempts=2, lease_expires_at=now()+timedelta(seconds=90)))
            with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
                before = db.scalar(select(func.count()).select_from(AnalysisArtifact))
                accepted = AnalysisWorkerStore(db).complete(uuid.UUID(recovery["job_id"]), 1, payload=raw, uncompressed_bytes=len(gzip.decompress(raw)), sha256=hashlib.sha256(raw).hexdigest(), summary=baseline["summary"], compute_ms=1)
                assert not accepted
                assert db.scalar(select(func.count()).select_from(AnalysisArtifact)) == before
            transaction.rollback()
    finally:
        if stopped:
            subprocess.run(["docker", "compose", "up", "-d", "--no-deps", "analysis-worker"], cwd=root, capture_output=True, check=True, timeout=60)
    result = wait(recovery)
    assert result["attempts"] == 2 and result["usage_uncertain_seconds"] == config.limits.wall_seconds+2
    assert reserved() == 0
    signal = next(row for row in result["summary"]["signals"] if row["id"] == first["nets"]["OUT"])
    assert abs(signal["summary"]["last"]-7) < 1e-10
    print(json.dumps({"status": "passed", "board_id": first["board_id"], "recovery_job_id": result["job_id"], "attempts": result["attempts"], "usage_uncertain_seconds": result["usage_uncertain_seconds"], "measured_compute_milliseconds": result["compute_milliseconds"], "outstanding_reservations": reserved(), "checks": ["cross-project concurrency", "concurrent idempotency", "pending cancellation", "board/project-delete reservation release", "lease recovery", "stale-attempt fencing", "real recovery solve"]}, indent=2))


if __name__ == "__main__":
    main()
