"""Persist real analysis tool traces, then follow them in the production browser.

Inference is paused and never invoked. A deliberately cancelled turn retains
actual tool evidence; no successful assistant answer is manufactured.
"""
import asyncio
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from types import SimpleNamespace
import uuid

from browser_qa import run_browser

from sqlalchemy import func, select

from analysis_qa import Api, create_fixture
from server.assistant.analysis_tools import AnalysisTools, RunSpiceArgs, AnalysisStatusArgs, AnalysisWindowArgs
from server.database import SessionLocal
from server.jobs.assistant_worker import claim, control, finish, update
from server.models import AssistantMessage, AnalysisJob


def main():
    root = Path(__file__).resolve().parents[2]
    compose = ["docker", "compose", "-f", str(root/"compose.yaml")]
    node = shutil.which("node")
    if node is None:
        raise SystemExit("Node and local Chrome are required")
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(AssistantMessage).where(AssistantMessage.status.in_(("pending", "running")))):
            raise SystemExit("Refusing to pause an active inference workload")
    container = subprocess.check_output([*compose, "ps", "-q", "assistant-worker"], cwd=root, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{12,64}", container):
        raise SystemExit("Expected one local inference worker")

    def state():
        return json.loads(subprocess.check_output(["docker", "inspect", "--format", "{{json .State}}", container], text=True))

    initial = state()
    if not initial["Running"] or initial["Paused"]:
        raise SystemExit("The inference worker must initially be running and unpaused")
    api = Api()
    name, password = "analysis_evidence_"+uuid.uuid4().hex[:12], secrets.token_urlsafe(32)
    email = name+"@example.com"
    owner = api.request("/auth/register", {"email": email, "username": name, "password": password, "display_name": "Analysis evidence QA"}, expected=201)["access_token"]
    fixture = create_fixture(api, owner)
    bid, rev = fixture["board_id"], fixture["rev"]
    board = api.request("/boards/"+bid, token=owner)
    user_id = api.request("/auth/me", token=owner)["user_id"]
    session_id, message_id = None, None
    try:
        subprocess.run([*compose, "pause", "assistant-worker"], cwd=root, check=True, timeout=30)
        assert state()["Paused"]
        session_id = api.request("/assistant/sessions", {"board_id": bid, "expected_rev": rev, "provider_consent": True}, owner, 201)["session_id"]
        message_id = uuid.UUID(api.request(f"/assistant/sessions/{session_id}/messages", {"client_request_id": str(uuid.uuid4()), "expected_rev": rev, "text": "Local verification: inspect actual solver tool evidence; cancel before inference."}, owner, 202)["message_id"])
        assert claim() == message_id
        bridge = AnalysisTools(session_factory=SessionLocal, board_id=bid, revision_id=board["revision_id"], revision=rev, user_id=user_id, message_id=message_id)

        async def execute():
            async def check():
                await asyncio.to_thread(control, message_id, heartbeat=True)

            async def tool(name, arguments, call_id):
                result = await bridge.execute(name, arguments, call_id=call_id, check=check)
                assert result.status in {"ok", "queued"}, result.status
                update(message_id, "tool_result", result.model_dump(mode="json", by_alias=True), SimpleNamespace(id=call_id, name=name, arguments=arguments.model_dump(mode="json")))
                return result.data

            submitted = await tool("run_spice", RunSpiceArgs.model_validate({"scenario_id": fixture["scenario_id"], "run": {"analysis": {"kind": "op"}}}), "native-op-submit")
            for index in range(12):
                completed = await tool("get_analysis", AnalysisStatusArgs(job_id=submitted["job_id"], wait_seconds=10), "native-op-status-"+str(index))
                if completed["status"] == "completed":
                    break
            assert completed["status"] == "completed"
            out = next(row for row in completed["summary"]["signals"] if row["id"] == fixture["nets"]["OUT"])
            axis = completed["summary"]["axis"]
            window = await tool("get_waveform_window", AnalysisWindowArgs(job_id=submitted["job_id"], signal_id=out["signal_id"], start=axis["start"], stop=axis["stop"], max_points=20), "native-op-window")
            assert window["points"] and completed["summary"]["provenance"]["version_output"]
            return completed

        job = asyncio.run(execute())
        # There was no model call or answer. Keep the real evidence on an
        # explicitly cancelled turn, just as cancellation during tools would.
        finish(message_id, error="cancelled")
        allowed = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HOME", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMFILES(X86)"}
        env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        env.update(PCB_E2E_ANALYSIS_EVIDENCE=json.dumps({**fixture, "session_id": session_id, "message_id": str(message_id), "job_id": job["job_id"], "email": email, "password": password}), PLAYWRIGHT_JSON_OUTPUT_NAME="test-results/analysis-evidence-report.json")
        run_browser([node, "node_modules/@playwright/test/cli.js", "test", "e2e/assistant-analysis-evidence.spec.ts", "--workers=1", "--output=test-results/analysis-evidence-runtime", "--reporter=line,json"], cwd=root/"client", env=env, timeout=210)
        with SessionLocal() as db:
            turn = db.get(AssistantMessage, message_id)
            saved_job = db.get(AnalysisJob, uuid.UUID(job["job_id"]))
            assert turn.status == "cancelled" and turn.response is None and turn.reserved_tokens == 0
            assert saved_job.status == "completed" and saved_job.reserved_seconds == 0 and saved_job.assistant_message_id == message_id
        print(json.dumps({"verification": "passed", "board_id": bid, "session_id": session_id, "message_id": str(message_id), "job_id": job["job_id"], "inference_used": False}, indent=2))
    finally:
        try:
            if session_id:
                api.request(f"/assistant/sessions/{session_id}/cancel", {}, owner)
            if message_id:
                finish(message_id, error="cancelled")
        finally:
            subprocess.run([*compose, "unpause", "assistant-worker"], cwd=root, check=True, timeout=30)
            restored = state()
            assert restored["Running"] and not restored["Paused"]
            print(json.dumps({"inference_worker_restored": True}))


if __name__ == "__main__":
    main()
