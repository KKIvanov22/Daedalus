"""Run the production editor against a generated, owned 10k saved KiCad board."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from tools.benchmark_saved_board_load import kicad_fixture
    from tools.saved_board_load_report_schema import validate_saved_board_load_report
else:
    from benchmark_saved_board_load import kicad_fixture
    from saved_board_load_report_schema import validate_saved_board_load_report

ROOT = Path(__file__).resolve().parents[2]
CLIENT = ROOT / "client"
SEED = 809
COMPONENTS = 10_000


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def run(origin: str, output: Path, timeout: float = 900) -> dict:
    source, _, _, _ = kicad_fixture(COMPONENTS, "shared_return", SEED)
    with tempfile.TemporaryDirectory(prefix="pcb-saved-board-load-") as temporary:
        fixture_path = Path(temporary) / f"scope-load-shared_return-{SEED}.kicad_pcb"
        fixture_path.write_bytes(source)
        environment = os.environ.copy()
        environment["PCB_E2E_ORIGIN"] = origin
        environment["PCB_SCOPE_LOAD_FIXTURE_PATH"] = str(fixture_path)
        npm = "npm.cmd" if os.name == "nt" else "npm"
        command = [npm, "exec", "--", "playwright", "test", "e2e/saved-board-load.spec.ts", "--workers=1", "--reporter=line"]
        result = subprocess.run(command, cwd=CLIENT, env=environment, capture_output=True, text=True, timeout=timeout, check=False)
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="")
    if result.returncode != 0:
        raise RuntimeError(f"Production browser load workflow failed with exit code {result.returncode}")

    measurements = None
    for line in result.stdout.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and value.get("board_id") and value.get("components") == COMPONENTS:
            measurements = value
    if measurements is None:
        raise RuntimeError("The browser test passed without emitting its saved-board measurements")

    report = {
        "schema": "assistant_saved_board_browser_load/1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "interpretation": "One authenticated production-client browser run against a saved synthetic 10k-component board. This is not a representative end-user population or a real engineering design.",
        "fixture": {"components": COMPONENTS, "terminals": COMPONENTS * 2, "topology": "shared_return", "seed": SEED, "source_bytes": len(source), "source_sha256": sha256(source)},
        "browser": {"origin": origin, "engine": "Playwright Chromium using the configured Chrome channel", "actual_ui_import_and_editor_reload": True, **measurements},
        "provider_calls": 0,
        "solver_calls": 0,
        "cleanup": {"project_deleted": True, "session_logged_out": True, "registered_evaluation_account_retained": True},
    }
    validate_saved_board_load_report(report)
    destination = output if output.is_absolute() else ROOT / output
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
    print(json.dumps({"output": destination.relative_to(ROOT).as_posix(), "browser": report["browser"], "fixture": report["fixture"]}, ensure_ascii=True))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default=os.environ.get("PCB_E2E_ORIGIN", "http://127.0.0.1:3000"))
    parser.add_argument("--timeout", type=float, default=900)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.origin, args.output, args.timeout)


if __name__ == "__main__":
    main()
