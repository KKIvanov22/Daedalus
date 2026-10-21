"""Verify owned immutable historical inputs without permitting stale execution."""
import json
import uuid

from analysis_qa import Api, create_fixture, submission
from server.assistant.engineering import ScenarioInput, scenario_digest


def main():
    api = Api()
    owner, foreign = api.register(), api.register()
    fixture = create_fixture(api, owner)
    board_id, revision, scenario_id = fixture["board_id"], fixture["rev"], fixture["scenario_id"]
    base = f"/assistant/boards/{board_id}"
    path = base+"/scenarios/"+scenario_id
    original = api.request(path+f"?expected_rev={revision}", token=owner)
    assert original["revision"] == revision and original["board_current_revision"] == revision
    assert scenario_digest(ScenarioInput.model_validate(original["inputs"])) == original["input_sha256"]
    assert api.request(path+f"?rev={revision}", token=owner)["inputs"] == original["inputs"]
    api.request(path, token=owner, expected=422)
    api.request(path+f"?expected_rev={revision}&rev={revision}", token=owner, expected=422)
    api.request(path+f"?rev={revision-1}", token=owner, expected=404)
    api.request(path+f"?rev={revision}", expected=401)
    api.request(path+f"?rev={revision}", token=foreign, expected=404)
    board = api.request("/boards/"+board_id, token=owner)
    moved = api.request(f"/boards/{board_id}/commits", {"base_revision_id": board["revision_id"], "client_commit_id": str(uuid.uuid4()), "operations": [{"operation_id": str(uuid.uuid4()), "type": "move_component", "payload": {"component_id": fixture["parts"]["R1"], "position": {"x": 26000000, "y": 10000000}}}]}, owner, 201)
    history = api.request(path+f"?rev={revision}", token=owner)
    assert history["inputs"] == original["inputs"] and history["input_sha256"] == original["input_sha256"]
    assert history["revision"] == revision and history["board_current_revision"] == moved["revision"]
    api.request(path+f"?expected_rev={revision}", token=owner, expected=409)
    api.request(path+f"?rev={revision}", token=foreign, expected=404)
    api.request(base+"/analyses", submission(fixture, {"kind": "op"}), owner, 409)
    api.request(base+"/analyses", {**submission(fixture, {"kind": "op"}), "expected_rev": moved["revision"]}, owner, 404)
    assert api.request(base+"/tools", {"expected_rev": moved["revision"], "tool": "get_scenarios"}, owner)["data"]["scenarios"] == []
    print(json.dumps({"status": "passed", "board_id": board_id, "scenario_id": scenario_id, "source_revision": revision, "current_revision": moved["revision"], "input_sha256": original["input_sha256"], "historical_read": "owned_and_immutable", "stale_execution": "rejected"}, indent=2))


if __name__ == "__main__":
    main()
