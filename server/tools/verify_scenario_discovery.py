"""Real authenticated scenario-input paging, binding and ownership checks."""
import json
import uuid

from analysis_qa import Api, create_fixture


def main():
    api = Api()
    owner, foreign = api.register(), api.register()
    fixture = create_fixture(api, owner)
    bid, rev = fixture["board_id"], fixture["rev"]
    base = f"/assistant/boards/{bid}"
    saved = api.request(base+f"/scenarios/{fixture['scenario_id']}?expected_rev={rev}", token=owner)
    text = "\U0001f9ea"*4000
    scenario = api.request(base+"/scenarios", {"expected_rev": rev, "inputs": {**saved["inputs"], "description": text}}, owner, 201)

    def read(**values):
        return api.request(base+"/tools", {"expected_rev": rev, "tool": "get_scenario_inputs", "scenario_id": scenario["scenario_id"], **values}, owner)

    cursor, parts = None, []
    while True:
        result = read(cursor=cursor)
        assert len(json.dumps(result, separators=(",", ":")).encode()) < 32000
        assert result["data"]["input_sha256"] == scenario["input_sha256"]
        parts.extend(row["text"] for row in result["data"]["rows"])
        cursor = result["data"]["next_cursor"]
        if cursor is None:
            break
    assert "".join(parts) == text
    sources = read(scenario_section="spice_models", sources_only=True)["data"]["rows"]
    assert len(sources) == 1 and sources[0]["component_id"] == fixture["parts"]["V1"]
    assert sources[0]["waveform_v"] == {"kind": "dc", "value": 5}
    assert sources[0]["connections"][0]["nets"] == [{"net_id": fixture["nets"]["IN"], "name": "IN"}]
    assert read(scenario_section="spice_models", target="R1")["data"]["rows"][0]["resistance_ohm"] == 1000
    first = read(scenario_section="spice_models", limit=1)
    cursor = first["data"]["next_cursor"]
    assert first["status"] == "partial" and cursor
    assert read(scenario_section="spice_models", cursor=cursor, limit=1)["data"]["rows"][0]["component_id"] != first["data"]["rows"][0]["component_id"]
    assert read(scenario_section="spice_models", cursor=cursor, limit=1, sources_only=True)["status"] == "invalid_request"
    assert read(scenario_section="spice_models", scenario_id=fixture["scenario_id"], cursor=cursor, limit=1)["status"] == "invalid_request"
    body = {"expected_rev": rev, "tool": "get_scenario_inputs", "scenario_id": scenario["scenario_id"]}
    api.request(base+"/tools", body, expected=401)
    api.request(base+"/tools", body, foreign, 404)
    assert read(scenario_id=str(uuid.uuid4()))["status"] == "invalid_request"
    other = create_fixture(api, owner)
    assert api.request(f"/assistant/boards/{other['board_id']}/tools", {**body, "expected_rev": other["rev"]}, owner)["status"] == "invalid_request"
    print(json.dumps({"status": "passed", "board_id": bid, "revision": rev, "scenario_id": scenario["scenario_id"], "sha256": scenario["input_sha256"], "exact_unicode_characters": len(text), "source_count": len(sources), "owned_paging_and_query_binding": "passed"}, indent=2))


if __name__ == "__main__":
    main()
