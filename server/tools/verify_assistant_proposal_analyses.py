"""Real configured-provider acceptance for model-requested proposal calculations.

Creates an isolated local QA account, canonical board, explicit saved scenario,
and asks the running assistant worker to prepare one exact edit with paired
calculations. No model output, tool result, or provider configuration is mocked.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import time
import uuid

from sqlalchemy import select

from analysis_qa import Api
from browser_qa import run_browser
from server.assistant.proposal_analysis_contracts import PreviewAnalysis
from server.assistant.proposal_sources import source_from_row
from server.assistant.sessions import digest
from server.core.config import settings
from server.database import SessionLocal
from server.models import AssistantEditProposal, AssistantMessage, AssistantToolRun


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="run the production editor review, commit, scenario reuse, and undo workflow")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    api = Api()
    name = "provider_requested_analysis_" + uuid.uuid4().hex[:16]
    email, password = name + "@example.com", secrets.token_urlsafe(32)
    owner = api.request("/auth/register", {
        "username": name, "email": email, "display_name": "Requested analysis provider QA", "password": password,
    }, expected=201)["access_token"]
    capabilities = api.request("/assistant/capabilities", token=owner)
    if not capabilities["ready"]:
        raise RuntimeError(capabilities["error_code"])

    project = api.request("/projects", {"name": "Configured-provider requested analysis acceptance"}, owner, 201)
    saved = api.request(f"/projects/{project['project_id']}/boards", {
        "name": "Requested calculation provider fixture", "width_nm": 60_000_000, "height_nm": 40_000_000,
    }, owner, 201)
    board_id = saved["board_id"]
    nets = {key: str(uuid.uuid4()) for key in ("IN", "OUT", "GND")}
    parts = {key: str(uuid.uuid4()) for key in ("V1", "R1", "C1")}

    def operation(kind, **payload):
        return {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": kind, "payload": payload}

    initial = api.request(f"/boards/{board_id}", token=owner)["board"]
    commands = [operation("create_net", net_id=value, name=key) for key, value in nets.items()]
    for index, (reference, kind, value) in enumerate((("V1", "voltage_source", "5V"), ("R1", "resistor", "1k"), ("C1", "capacitor", "100nF"))):
        definition = next(row for row in initial["component_definitions"] if row["generic_type"] == kind)
        footprint = next(row for row in initial["footprint_definitions"] if row["name"].startswith(kind + "_"))
        commands.append(operation("place_component", component_id=parts[reference], definition_id=definition["id"], footprint_id=footprint["id"], reference=reference, value=value,
                                  position={"x": 10_000_000 + index * 10_000_000, "y": 10_000_000}))
    api.request(f"/boards/{board_id}/commits", {
        "base_revision_id": saved["revision_id"], "client_commit_id": str(uuid.uuid4()), "operations": commands,
    }, owner, 201)
    saved = api.request(f"/boards/{board_id}", token=owner)
    part_nets = {"V1": ("IN", "GND"), "R1": ("IN", "OUT"), "C1": ("OUT", "GND")}
    assignments = []
    for component in saved["board"]["components"]:
        definition = next(row for row in saved["board"]["component_definitions"] if row["id"] == component["definition_id"])
        terminals = [row for row in saved["board"]["terminals"] if row["component_id"] == component["id"]]
        for terminal in terminals:
            pin_index = next(index for index, pin in enumerate(definition["pins"]) if pin["id"] == terminal["pin_id"])
            assignments.append(operation("assign_pad_to_net", terminal_id=terminal["id"], net_id=nets[part_nets[component["reference"]][pin_index]]))
    api.request(f"/boards/{board_id}/commits", {
        "base_revision_id": saved["revision_id"], "client_commit_id": str(uuid.uuid4()), "operations": assignments,
    }, owner, 201)
    base = api.request(f"/boards/{board_id}", token=owner)
    base_board = base["board"]
    base_revision = base["revision"]
    resistor = next(row for row in base_board["components"] if row["id"] == parts["R1"])
    moved_position = {"x": resistor["position"]["x"] + 12_345, "y": resistor["position"]["y"] + 6_789}

    scenario = api.request(f"/assistant/boards/{board_id}/scenarios", {
        "expected_rev": base_revision,
        "inputs": {
            "name": "Explicit requested-analysis assumptions",
            "description": "Synthetic QA assumptions; no measured or verified ratings",
            "components": [{
                "component_id": parts["R1"],
                "power": {"model": "specified_dissipation", "power_w": 4},
                "thermal": {"ambient_c": 20, "theta_ja_c_per_w": 10, "junction_threshold_c": 55,
                            "conditions": "Explicit unchanged assumed board and airflow"},
                "source_note": "Synthetic fixed dissipation, not inferred from the part value",
            }],
        },
    }, owner, 201)

    session = api.request("/assistant/sessions", {
        "board_id": board_id, "expected_rev": base_revision, "provider_consent": True,
    }, owner, 201)
    path = f"/assistant/sessions/{session['session_id']}"
    instruction = (
        f"Prepare exactly one unapproved edit draft on the pinned saved revision {base_revision}. "
        f"Move only resistor R1 ({parts['R1']}) to the exact canonical nanometre position "
        f"({moved_position['x']}, {moved_position['y']}). "
        f"In that same proposal intent, request exactly one thermal calculation for R1 {parts['R1']} "
        f"using the existing saved scenario {scenario['scenario_id']} from revision {base_revision}. "
        "It uses only the explicit synthetic user assumptions in that scenario. "
        "Inspect the exact canonical component preimage with one targeted read: collection components, target R1, "
        "fields [position]. Do not discover field names or make unrelated reads. Then select only move_component and "
        "call propose_edit. Include that request in analysis_requests. "
        "After a successful draft, call get_proposal_analysis for index 0 in the proposed phase and follow any returned "
        "cursor until page_complete is true. The editor will present baseline and proposed values "
        "for explicit human review. "
        "Finish with the actual proposal ID and a show_proposal action, cite the successful proposal and calculation calls, "
        "state that these are unverified user assumptions, and do not approve, commit, undo, or claim a verified rating."
    )
    message = api.request(path + "/messages", {
        "client_request_id": str(uuid.uuid4()), "expected_rev": base_revision, "text": instruction,
    }, owner, 202)
    report = {
        "verification": "running", "provider": capabilities["provider"], "model": capabilities["model"],
        "board_id": board_id, "scenario_id": scenario["scenario_id"], "session_id": session["session_id"],
        "message_id": message["message_id"], "base_revision": base_revision,
    }
    message_id = uuid.UUID(message["message_id"])
    try:
        deadline = time.monotonic() + settings.assistant_turn_seconds + 45
        while time.monotonic() < deadline:
            history = api.request(path, token=owner)
            turn = next(item for item in history["messages"] if item["message_id"] == message["message_id"])
            if turn["status"] not in {"pending", "running"}:
                break
            time.sleep(1)
        else:
            raise RuntimeError("worker_verification_deadline")
        if turn["status"] != "completed":
            raise RuntimeError(turn["error_code"] or turn["status"])

        runs = api.request(path + f"/messages/{message['message_id']}/evidence", token=owner)["runs"]
        successful = [row for row in runs if row["tool"] == "propose_edit" and row["result"]["status"] == "ok"]
        if len(successful) != 1:
            raise AssertionError("Expected exactly one successful model-created draft")
        proposal_run = successful[0]
        proposal_id = proposal_run["result"]["data"]["proposal"]["proposal_id"]
        response = turn["response"]
        cited_calls = set(response["evidence_ids"])
        if proposal_run["call_id"] not in cited_calls:
            raise AssertionError("Final answer did not cite the successful proposal call")
        if response["proposal_id"] != proposal_id and not any(
            action.get("type") == "show_proposal" and action.get("proposal_id") == proposal_id
            for action in response["actions"]
        ):
            raise AssertionError("Final answer did not navigate to the exact proposal")
        analysis_runs = [row for row in runs if row["tool"] == "get_proposal_analysis" and row["result"]["status"] in {"ok", "partial"}]
        required_analysis_reads = {(0, "proposed")}
        actual_analysis_reads = {
            (row["result"]["data"]["analysis_index"], row["result"]["data"]["phase"])
            for row in analysis_runs
        }
        if actual_analysis_reads != required_analysis_reads or not all(row["call_id"] in cited_calls for row in analysis_runs):
            raise AssertionError("Final answer must cite the proposed thermal result read")
        if any(not row["result"]["data"]["page_complete"] or row["result"]["data"]["next_cursor"] is not None for row in analysis_runs):
            raise AssertionError("Model thermal read left a target page incomplete")

        detail = api.request(f"/assistant/proposals/{proposal_id}", token=owner)
        if detail["status"] != "draft":
            raise AssertionError("Model-created proposal is not an immutable unapproved draft")
        raw_artifact = api.request(f"/assistant/proposals/{proposal_id}/artifact", token=owner, binary=True)
        if hashlib.sha256(raw_artifact).hexdigest() != detail["payload_sha256"]:
            raise AssertionError("Model proposal artifact hash does not match its stored receipt")
        artifact = json.loads(raw_artifact)

        expected_preview = deepcopy(base_board)
        delta = {
            "x": moved_position["x"] - resistor["position"]["x"],
            "y": moved_position["y"] - resistor["position"]["y"],
        }
        for component in expected_preview["components"]:
            if component["id"] == parts["R1"]:
                component["position"] = moved_position
        for terminal in expected_preview["terminals"]:
            if terminal["component_id"] == parts["R1"]:
                terminal["position"] = {
                    "x": terminal["position"]["x"] + delta["x"],
                    "y": terminal["position"]["y"] + delta["y"],
                }
        if artifact["preview"] != expected_preview:
            raise AssertionError("Model draft changed entities outside the exact QA request")

        requested = artifact["intent"]["analysis_requests"]
        expected_requests = [{"analysis": "thermal", "scenario_id": scenario["scenario_id"], "target_ids": [parts["R1"]]}]
        normalize = lambda values: [(item["analysis"], item["scenario_id"], tuple(sorted(item["target_ids"]))) for item in values]
        if normalize(requested) != normalize(expected_requests):
            raise AssertionError("Model proposal did not retain the exact requested calculations")
        calculations = [PreviewAnalysis.model_validate(value) for value in artifact["checks"]["bound_analyses"]]
        if len(calculations) != 1:
            raise AssertionError("Expected one server-calculated paired result")
        thermal = calculations[0]
        if thermal.baseline.results[0].component.junction_estimate_c != 60 or thermal.proposed.results[0].component.junction_estimate_c != 60:
            raise AssertionError("Thermal results do not match the saved explicit scenario assumptions")
        if thermal.proposed.results[0].component.scenario_threshold_status != "exceeded":
            raise AssertionError("Thermal estimate did not preserve the user-supplied threshold result")
        if api.request(f"/boards/{board_id}", token=owner)["revision_id"] != base["revision_id"]:
            raise AssertionError("Creating the proposal modified the saved board")

        ok_tools = {row["tool"] for row in runs if row["result"]["status"] == "ok"}
        if not {"get_edit_target", "select_edit_operations", "propose_edit", "get_proposal_analysis"}.issubset(ok_tools):
            raise AssertionError("Model turn omitted a required canonical inspection, proposal, or analysis read")
        with SessionLocal() as db:
            proposal = db.get(AssistantEditProposal, uuid.UUID(proposal_id))
            source = source_from_row(proposal)
            stored_message = db.get(AssistantMessage, message_id)
            proposal_trace = db.scalar(select(AssistantToolRun).where(
                AssistantToolRun.message_id == message_id,
                AssistantToolRun.call_id == proposal_run["call_id"],
            ))
            if source.message_id != message_id or source.request_sha256 != stored_message.request_hash or source.model != stored_message.model:
                raise AssertionError("Proposal source is not bound to the exact completed provider request")
            if source.arguments_sha256 != proposal_trace.arguments_digest or artifact["source"] != source.model_dump(mode="json"):
                raise AssertionError("Proposal source does not match the persisted tool call and artifact")

        if not 0 < turn["usage"]["total_tokens"] <= settings.assistant_max_total_tokens:
            raise AssertionError("Real provider turn exceeded the configured token budget")
        report.update(
            verification="passed", proposal_id=proposal_id, analysis_reads=len(analysis_runs),
            tool_calls=[{"tool": row["tool"], "status": row["result"]["status"], "call_id": row["call_id"]} for row in runs],
            usage=turn["usage"], analysis_count=len(calculations), saved_revision_unchanged=True,
        )

        if args.browser:
            allowed = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HOME", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMFILES(X86)"}
            environment = {key: value for key, value in os.environ.items() if key.upper() in allowed}
            environment["PCB_E2E_PROPOSAL_ANALYSES"] = json.dumps({
                "email": email, "password": password, "project_id": project["project_id"], "board_id": board_id,
                "session_id": session["session_id"], "message_id": message["message_id"], "proposal_id": proposal_id,
                "scenario_id": scenario["scenario_id"], "base_revision": base_revision,
                "r_id": parts["R1"], "analysis_count": 1,
            })
            browser_report = root / "client" / "test-results" / "provider-proposal-analyses-report.json"
            environment["PLAYWRIGHT_JSON_OUTPUT_NAME"] = str(browser_report)
            node = shutil.which("node")
            if not node:
                raise RuntimeError("Node is required for the production browser gate")
            run_browser([
                node, "node_modules/@playwright/test/cli.js", "test", "e2e/assistant-proposal-analyses.spec.ts",
                "--workers=1", "--output=test-results/provider-proposal-analyses-runtime", "--reporter=line,json",
            ], cwd=root / "client", env=environment, timeout=600)
            stats = json.loads(browser_report.read_bytes())["stats"]
            if stats["expected"] != 1 or stats["unexpected"] != 0 or stats["skipped"] != 0:
                raise AssertionError("Configured-provider calculation browser workflow did not pass exactly once")
            report["real_browser_review_commit_scenario_reuse_and_undo"] = True

        print(json.dumps(report, indent=2))
    except Exception as error:
        try:
            api.request(path + "/cancel", {}, owner)
        except Exception:
            pass
        report.update(verification="failed", error=str(error) if isinstance(error, (RuntimeError, AssertionError)) else type(error).__name__)
        print(json.dumps(report, indent=2))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
