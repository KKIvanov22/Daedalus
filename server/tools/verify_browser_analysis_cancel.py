"""Real queued-cancellation browser check with a temporarily paused local worker.

Refuses an active workload or an already-paused worker. Always restores the
worker, including browser failure/interruption. Never forwards application keys
to the browser test process. Requires Docker and local Chrome.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid

from browser_qa import run_browser


def main():
    root = Path(__file__).resolve().parents[2]
    compose = ["docker", "compose", "-f", str(root/"compose.yaml")]
    browser_keys = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HOME", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMFILES(X86)"}
    browser_env = {key: value for key, value in os.environ.items() if key.upper() in browser_keys}
    browser_env.update(PCB_E2E_SOLVER_PAUSED="1", PLAYWRIGHT_JSON_OUTPUT_NAME="test-results/analysis-cancellation-report.json")
    node = shutil.which("node")
    if node is None:
        raise SystemExit("Node is required for the real browser check")
    from sqlalchemy import func, select
    from server.database import SessionLocal
    from server.models import AnalysisJob

    with SessionLocal() as db:
        active = db.scalar(select(func.count()).select_from(AnalysisJob).where(AnalysisJob.status.in_(("pending", "running"))))
        if active:
            raise SystemExit("Refusing to pause the solver while analysis jobs are active")
    container = subprocess.check_output([*compose, "ps", "-q", "analysis-worker"], cwd=root, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{12,64}", container):
        raise SystemExit("Expected one local analysis worker")
    def state():
        return json.loads(subprocess.check_output(["docker", "inspect", "--format", "{{json .State}}", container], text=True))
    initial = state()
    if not initial["Running"] or initial["Paused"]:
        raise SystemExit("The local analysis worker must initially be running and unpaused")
    try:
        subprocess.run([*compose, "pause", "analysis-worker"], cwd=root, check=True, timeout=30)
        if not state()["Paused"]:
            raise RuntimeError("The solver worker was not paused")
        run_browser([node, "node_modules/@playwright/test/cli.js", "test", "e2e/assistant-analysis-cancel.spec.ts", "--workers=1", "--output=test-results/analysis-cancel-runtime", "--reporter=line,json"], cwd=root/"client", env=browser_env, timeout=210)
    finally:
        subprocess.run([*compose, "unpause", "analysis-worker"], cwd=root, check=True, timeout=30)
        restored = state()
        if not restored["Running"] or restored["Paused"]:
            raise RuntimeError("The local solver worker did not return to its original running state")
        print(json.dumps({"solver_worker_restored": True}))
    report = json.loads((root/"client/test-results/analysis-cancellation-report.json").read_text(encoding="utf-8"))
    import base64
    for suite in report["suites"]:
        for spec in suite["specs"]:
            for test in spec["tests"]:
                for result in test["results"]:
                    for attachment in result.get("attachments", []):
                        if attachment["name"] == "cancel-report":
                            value = json.loads(base64.b64decode(attachment["body"])) if attachment.get("body") else json.loads(Path(attachment["path"]).read_text(encoding="utf-8"))
                            with SessionLocal() as db:
                                job = db.get(AnalysisJob, uuid.UUID(value["jobId"]))
                                assert job.status == "cancelled" and job.attempts == 0 and job.reserved_seconds == 0 and job.artifact_id is None
                            print(json.dumps({**value, "verification": "passed", "reserved_seconds": 0}, indent=2))
                            return
    raise AssertionError("The browser did not attach its cancellation verification identity")


if __name__ == "__main__":
    main()
