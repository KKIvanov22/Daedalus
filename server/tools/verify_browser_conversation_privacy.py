"""Real privacy UI without inference; always restores the idle local worker."""
import base64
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
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HOME", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMFILES(X86)"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(PCB_E2E_INFERENCE_PAUSED="1", PLAYWRIGHT_JSON_OUTPUT_NAME="test-results/conversation-privacy-report.json")
    node = shutil.which("node")
    if node is None:
        raise SystemExit("Node and local Chrome are required")
    from sqlalchemy import func, select
    from server.database import SessionLocal
    from server.models import AssistantMessage, AssistantSession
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
        raise SystemExit("The local inference worker must initially be running and unpaused")
    try:
        subprocess.run([*compose, "pause", "assistant-worker"], cwd=root, check=True, timeout=30)
        assert state()["Paused"]
        run_browser([node, "node_modules/@playwright/test/cli.js", "test", "e2e/assistant-conversation-privacy.spec.ts", "--workers=1", "--output=test-results/conversation-privacy-runtime", "--reporter=line,json"], cwd=root/"client", env=env, timeout=210)
    finally:
        subprocess.run([*compose, "unpause", "assistant-worker"], cwd=root, check=True, timeout=30)
        assert state()["Running"] and not state()["Paused"]
        print(json.dumps({"inference_worker_restored": True}))
    report = json.loads((root/"client/test-results/conversation-privacy-report.json").read_text(encoding="utf-8"))
    for suite in report["suites"]:
        for spec in suite["specs"]:
            for test in spec["tests"]:
                for result in test["results"]:
                    for attachment in result.get("attachments", []):
                        if attachment["name"] == "privacy-report":
                            value = json.loads(base64.b64decode(attachment["body"])) if attachment.get("body") else json.loads(Path(attachment["path"]).read_text(encoding="utf-8"))
                            with SessionLocal() as db:
                                row = db.get(AssistantSession, uuid.UUID(value["sessionId"]))
                                assert row is None or row.deleted_at is not None
                            print(json.dumps({"verification": "passed", **value}, indent=2))
                            return
    raise AssertionError("The real browser did not attach a privacy verification identity")


if __name__ == "__main__":
    main()
