"""Verify persisted scenarios and engineering tools against a real stack.

Creates isolated QA accounts/board. --with-model additionally requires a live
configured provider and verifies actual recorded scenario tool calls.
"""
import argparse
import json
import secrets
import time
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--with-model", action="store_true")
    args = parser.parse_args()

    def request(path, body=None, token=None, expected=200):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = Request(args.base_url.rstrip("/") + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        try:
            response = urlopen(req, timeout=60)
        except HTTPError as error:
            if error.code != expected:
                raise AssertionError(f"{path}: HTTP {error.code}: {error.read().decode()}") from error
            return json.load(error)
        with response:
            assert response.status == expected, (path, response.status, expected)
            return json.load(response)

    def register():
        name = "analysis_qa_" + uuid.uuid4().hex[:14]
        return request("/auth/register", {"email": name+"@example.com", "username": name, "display_name": "Engineering QA", "password": secrets.token_urlsafe(32)}, expected=201)["access_token"]

    owner, foreign = register(), register()
    project = request("/projects", {"name": "Scenario engineering QA"}, owner, 201)
    board = request(f"/projects/{project['project_id']}/boards", {"name": "Real analysis verification", "width_nm": 60000000, "height_nm": 40000000}, owner, 201)
    definition = next(row for row in board["board"]["component_definitions"] if row["generic_type"] == "resistor")
    footprint = next(row for row in board["board"]["footprint_definitions"] if row["name"].startswith("resistor"))
    uid = str(uuid.uuid4())

    def operation(kind, payload):
        return {"operation_id": str(uuid.uuid4()), "type": kind, "payload": payload}

    board = request(f"/boards/{board['board_id']}/commits", {"base_revision_id": board["revision_id"], "client_commit_id": str(uuid.uuid4()), "operations": [operation("place_component", {"component_id": uid, "definition_id": definition["id"], "footprint_id": footprint["id"], "reference": "R1", "position": {"x": 10000000, "y": 10000000}, "value": "100"})]}, owner, 201)
    bid, rev = board["board_id"], board["revision"]
    path = f"/assistant/boards/{bid}"
    body = {"expected_rev": rev, "inputs": {"name": "Specified 0.2 A", "components": [{"component_id": uid, "power": {"model": "resistor", "resistance_ohm": 100, "current_a": .2}, "thermal": {"ambient_c": 40, "theta_ja_c_per_w": 25, "junction_threshold_c": 125, "conditions": "Hypothetical board/airflow for calculator verification only"}, "source_note": "User supplied QA operating assumptions; not a datasheet or measurement"}]}}
    request(path+"/scenarios", body, expected=401)
    request(path+"/scenarios", body, foreign, 404)
    saved = request(path+"/scenarios", body, owner, 201)
    assert request(path+"/scenarios", body, owner, 201)["scenario_id"] == saved["scenario_id"]
    detail_path = path+f"/scenarios/{saved['scenario_id']}?expected_rev={rev}"
    assert request(detail_path, token=owner)["inputs"]["components"][0]["source_note"] == body["inputs"]["components"][0]["source_note"]
    request(detail_path, token=foreign, expected=404)

    def tool(name, **scope):
        return request(path+"/tools", {"expected_rev": rev, "tool": name, **scope}, owner)

    rows = tool("get_scenarios")["data"]["scenarios"]
    assert len(rows) == 1 and rows[0]["scenario_id"] == saved["scenario_id"]
    result = tool("analyze_thermal", scenario_id=saved["scenario_id"], anchors=["R1"])
    row = result["data"]["results"][0]
    assert abs(row["dissipation_w"]-4) < 1e-10
    assert abs(row["junction_estimate_c"]-140) < 1e-10
    assert row["scenario_threshold_status"] == "exceeded" and row["thermal_limit_status"] == "not_evaluated"
    assert tool("analyze_power", scenario_id=str(uuid.uuid4()), anchors=["R1"])["status"] == "invalid_request"
    request(path+"/tools", {"expected_rev": rev, "tool": "get_scenarios"}, foreign, 404)
    request(path+"/scenarios", {**body, "expected_rev": rev-1}, owner, 409)
    outputs = {"status": "passed", "board_id": bid, "revision": rev, "scenario_id": saved["scenario_id"], "dissipation_w": row["dissipation_w"], "junction_estimate_c": row["junction_estimate_c"]}
    if args.with_model:
        session = request("/assistant/sessions", {"board_id": bid, "expected_rev": rev, "provider_consent": True}, owner, 201)
        session_path = "/assistant/sessions/"+session["session_id"]
        queued = request(session_path+"/messages", {"client_request_id": str(uuid.uuid4()), "expected_rev": rev, "selected": [uid], "text": "Use get_scenarios and analyze_thermal with the saved scenario for R1. Explain its dissipation and estimated junction temperature. Distinguish the user scenario threshold from a verified rating, and state the thermal assumptions. Cite actual evidence."}, owner, 202)
        deadline = time.monotonic()+150
        while time.monotonic() < deadline:
            turn = next(row for row in request(session_path, token=owner)["messages"] if row["message_id"] == queued["message_id"])
            if turn["status"] not in {"pending", "running"}:
                break
            time.sleep(1)
        assert turn["status"] == "completed", (turn["status"], turn["error_code"])
        runs = request(session_path+f"/messages/{queued['message_id']}/evidence", token=owner)["runs"]
        assert {"get_scenarios", "analyze_thermal"} <= {row["tool"] for row in runs}
        evidence = next(row["result"]["data"] for row in runs if row["tool"] == "analyze_thermal")
        assert evidence["scenario_id"] == saved["scenario_id"]
        assert abs(evidence["results"][0]["junction_estimate_c"]-140) < 1e-10
        outputs.update(message_id=queued["message_id"], tools=[row["tool"] for row in runs], usage=turn["usage"])
    # A new editor revision must not inherit an old scenario implicitly.
    moved = request(f"/boards/{bid}/commits", {"base_revision_id": board["revision_id"], "client_commit_id": str(uuid.uuid4()), "operations": [operation("move_component", {"component_id": uid, "position": {"x": 12000000, "y": 10000000}})]}, owner, 201)
    request(path+"/tools", {"expected_rev": rev, "tool": "analyze_power", "scenario_id": saved["scenario_id"], "anchors": ["R1"]}, owner, 409)
    rev = moved["revision"]
    assert tool("get_scenarios")["data"]["scenarios"] == []
    assert tool("analyze_thermal", scenario_id=saved["scenario_id"], anchors=["R1"])["status"] == "invalid_request"
    print(json.dumps(outputs, indent=2))


if __name__ == "__main__":
    main()
