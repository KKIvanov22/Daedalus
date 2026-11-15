"""Real production editor proposal/approval/undo and recovery workflows."""
import json
import os
from pathlib import Path
import shutil

from browser_qa import run_browser


if __name__=="__main__":
    root=Path(__file__).resolve().parents[2]
    allowed={"PATH","SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","TEMP","TMP","HOME","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)"}
    environment={key:value for key,value in os.environ.items() if key.upper() in allowed}
    report=root/"client/test-results/edit-review-report.json"
    environment["PLAYWRIGHT_JSON_OUTPUT_NAME"]=str(report)
    node=shutil.which("node");assert node,"Node and Chrome are required"
    run_browser([node,"node_modules/@playwright/test/cli.js","test","e2e/assistant-edit-review.spec.ts","--workers=1","--output=test-results/edit-review-runtime","--reporter=line,json"],cwd=root/"client",env=environment,timeout=720)
    stats=json.loads(report.read_bytes())["stats"]
    assert stats["expected"]==5 and stats["unexpected"]==0 and stats["skipped"]==0
    print(json.dumps({"verification":"passed","real_editor_workflows":5,"explicit_approval_and_inverse":True,"lost_delivery_recovery":True,
        "cross_tab_logout":True,"desktop_mobile_accessibility":True,"inference_used":False},indent=2))
