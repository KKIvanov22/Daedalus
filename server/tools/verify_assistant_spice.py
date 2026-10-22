"""Real provider -> durable turn -> solver worker -> private result evidence.

Creates an owned RC board on the local stack; never prints credentials. Requires
the configured inference provider and all Docker workers. No model or solver
responses are mocked. Editor workflows have separate real-browser checks.
"""
import asyncio
import json
import math
import time
import uuid

from analysis_qa import Api, create_fixture
from server.assistant.analysis_tools import AnalysisHistoryArgs, AnalysisStatusArgs, AnalysisTools, AnalysisWindowArgs
from server.database import SessionLocal
from server.core.config import settings
from server.models import AnalysisJob


def main():
    api = Api()
    owner = api.register()
    fixture = create_fixture(api, owner)
    bid, rev = fixture["board_id"], fixture["rev"]
    metadata = api.request(f"/assistant/boards/{bid}/tools", {"expected_rev": rev, "tool": "get_scenarios"}, owner)["data"]["scenarios"]
    assert len(metadata) == 1 and metadata[0]["has_spice"] and metadata[0]["spice_model_count"] == 3
    assert metadata[0]["spice_scope"] == "whole_board"
    missing = api.request(f"/assistant/boards/{bid}/tools", {"expected_rev": rev, "tool": "analyze_power", "scenario_id": fixture["scenario_id"], "anchors": [fixture["parts"]["R1"]]}, owner)
    assert missing["data"]["results"][0]["status"] == "insufficient_inputs"
    session = api.request("/assistant/sessions", {"board_id": bid, "expected_rev": rev, "provider_consent": True}, owner, 201)
    path = "/assistant/sessions/"+session["session_id"]
    queued = api.request(path+"/messages", {"client_request_id": str(uuid.uuid4()), "expected_rev": rev, "text": "Discover the saved explicit SPICE scenario using get_scenarios. Inspect its exact saved spice_models with get_scenario_inputs (sources_only=false, limit=10) before selecting the analysis. Use run_spice for its operating point. Use get_analysis with wait_seconds=10 to obtain the actual completed summary; poll again within budget if it is still pending. Then use get_waveform_window for the OUT voltage with the signal ID and exact axis bounds from that summary (real representation, max_points=20). Explain the actual OUT result, its model assumptions, and limits. Cite the executed result evidence. Do not substitute hand calculations for the real solver."}, owner, 202)
    deadline = time.monotonic()+180
    while time.monotonic() < deadline:
        turn = next(row for row in api.request(path, token=owner)["messages"] if row["message_id"] == queued["message_id"])
        if turn["status"] not in {"pending", "running"}:
            break
        time.sleep(1)
    runs = api.request(path+f"/messages/{queued['message_id']}/evidence", token=owner)["runs"]
    if turn["status"] != "completed":
        print(json.dumps({"status": turn["status"], "error_code": turn["error_code"], "board_id": bid, "message_id": queued["message_id"], "actual_tools": [{"tool": row["tool"], "status": row["result"]["status"]} for row in runs]}, indent=2))
        raise AssertionError("The model-backed verification did not produce a completed answer")
    assert {"get_scenarios", "get_scenario_inputs", "run_spice", "get_analysis", "get_waveform_window"} <= {row["tool"] for row in runs}, [row["tool"] for row in runs]
    switches = [row for row in runs if row["tool"] == "select_toolset"]
    assert len(switches) >= 2 and all(row["result"]["evidence"] == [] for row in switches)
    assert not {row["call_id"] for row in switches}.intersection(turn["response"]["evidence_ids"])
    assert turn["usage"]["total_tokens"] <= settings.assistant_max_total_tokens
    assert turn["usage"]["tool_schema_bytes"] > 0
    models = [row for run in runs if run["tool"] == "get_scenario_inputs" for row in run["result"]["data"].get("rows", [])]
    assert any(row.get("model") == "voltage_source" and row["waveform_v"]["value"] == 5 for row in models)
    completed = next(row for row in runs if row["tool"] == "get_analysis" and row["result"]["data"].get("status") == "completed")
    data = completed["result"]["data"]
    assert data["rev"] == rev and data["scenario_id"] == fixture["scenario_id"]
    signal = next(row for row in data["summary"]["signals"] if row["id"] == fixture["nets"]["OUT"])
    assert signal["label"] == "OUT"
    assert data["summary"]["circuit_reference"] == {"id": fixture["nets"]["GND"], "label": "GND"}
    assert math.isclose(signal["summary"]["min"]["value"], 5, abs_tol=1e-7), signal
    window = next(row for row in runs if row["tool"] == "get_waveform_window")["result"]
    assert window["status"] == "ok" and window["data"]["id"] == fixture["nets"]["OUT"]
    assert window["data"]["label"] == "OUT"
    assert math.isclose(window["data"]["points"][0][1], 5, abs_tol=1e-7)
    assert completed["call_id"] in turn["response"]["evidence_ids"] or next(row["call_id"] for row in runs if row["tool"] == "get_waveform_window") in turn["response"]["evidence_ids"]
    assert data["summary"]["provenance"]["version_output"]
    user_id = api.request("/auth/me", token=owner)["user_id"]
    board = api.request("/boards/"+bid, token=owner)
    scope = dict(session_factory=SessionLocal, board_id=bid, revision_id=board["revision_id"], revision=rev, user_id=user_id, message_id=queued["message_id"])
    with SessionLocal() as db:
        stored = db.get(AnalysisJob, uuid.UUID(data["job_id"]))
        assert str(stored.assistant_message_id) == queued["message_id"]
        submitted_call = next(row["call_id"] for row in runs if row["tool"] == "run_spice")
        assert stored.client_request_id == uuid.uuid5(uuid.UUID(queued["message_id"]), submitted_call)
        assert stored.reserved_seconds == 0

    async def verify_scope():
        async def check():
            pass
        bridge = AnalysisTools(**scope)
        history = await bridge.execute("list_analyses", AnalysisHistoryArgs(limit=1), call_id="history-qa", check=check)
        assert history.status == "ok" and history.data["jobs"][0]["job_id"] == data["job_id"]
        assert history.data["jobs"][0]["summary"] == {} and history.data["jobs"][0]["signal_count"] == 3
        axis = data["summary"]["axis"]
        window = await bridge.execute("get_waveform_window", AnalysisWindowArgs(job_id=data["job_id"], signal_id=signal["signal_id"], start=axis["start"], stop=axis["stop"], max_points=20), call_id="window-qa", check=check)
        assert window.status == "ok" and math.isclose(window.data["points"][0][1], 5, abs_tol=1e-7)
        foreign = api.register()
        foreign_user = api.request("/auth/me", token=foreign)["user_id"]
        for other_scope in ({**scope, "user_id": foreign_user}, {**scope, "revision_id": uuid.uuid4()}):
            rejected = await AnalysisTools(**other_scope).execute("get_analysis", AnalysisStatusArgs(job_id=data["job_id"]), call_id="scope-qa", check=check)
            assert rejected.status == "invalid_request" and rejected.data["http_status"] == 404 and not rejected.evidence
    asyncio.run(verify_scope())
    print(json.dumps({"status": "passed", "board_id": bid, "rev": rev, "scenario_id": fixture["scenario_id"], "message_id": queued["message_id"], "job_id": data["job_id"], "out_v": signal["summary"]["min"]["value"], "tools": [row["tool"] for row in runs], "usage": turn["usage"], "server_binding_and_read_isolation": "passed"}, indent=2))


if __name__ == "__main__":
    main()
