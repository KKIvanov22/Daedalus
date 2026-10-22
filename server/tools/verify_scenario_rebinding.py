"""Real revision review, atomic lineage, concurrent retries and isolation."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import uuid
from unittest.mock import patch

from analysis_qa import Api, create_fixture
from server.assistant.scenario_rebinding import preview, confirm
from server.core.config import settings
from server.database import SessionLocal


def main():
    api = Api()
    owner, foreign = api.register(), api.register()
    fixture = create_fixture(api, owner)
    bid = fixture["board_id"]
    board = api.request(f"/boards/{bid}", token=owner)

    def op(kind, **payload):
        return {"operation_id": str(uuid.uuid4()), "type": kind, "payload": payload}

    def commit(operations):
        nonlocal board
        board = api.request(f"/boards/{bid}/commits", {"base_revision_id": board["revision_id"], "client_commit_id": str(uuid.uuid4()), "operations": operations}, owner, 201)

    definition = next(row for row in board["board"]["component_definitions"] if row["generic_type"] == "resistor")
    footprint = next(row for row in board["board"]["footprint_definitions"] if row["name"].startswith("resistor_"))
    extras = [str(uuid.uuid4()) for _ in range(22)]
    commit([op("place_component", component_id=uid, definition_id=definition["id"], footprint_id=footprint["id"], reference=f"RQ{index}", value="1k", position={"x": 5000000+(index%8)*6000000, "y": 20000000+(index//8)*6000000}) for index, uid in enumerate(extras)])
    commit([op("assign_pad_to_net", terminal_id=row["id"], net_id=fixture["nets"]["IN"] if row["pin_id"] == definition["pins"][0]["id"] else fixture["nets"]["GND"]) for row in board["board"]["terminals"] if row["component_id"] in extras])
    base = f"/assistant/boards/{bid}/scenarios"
    original = api.request(base+f"/{fixture['scenario_id']}?rev={fixture['rev']}", token=owner)
    inputs = deepcopy(original["inputs"])
    inputs["name"] = "Explicit 25-device revision reuse"
    inputs["spice"]["elements"].extend({"component_id": uid, "model": "resistor", "positive_pin_id": definition["pins"][0]["id"], "negative_pin_id": definition["pins"][1]["id"], "resistance_ohm": 1000, "source_note": "Explicit extra resistor for paginated revision review"} for uid in extras)
    source_rev = board["revision"]
    sources = []
    for index in range(21):
        sources.append(api.request(base, {"expected_rev": source_rev, "inputs": {**inputs, "description": f"Owned distinct case {index}"}}, owner, 201))
    source = sources[0]
    legacy = api.request(base, {"expected_rev": source_rev, "inputs": {"name": "Explicit calculator-only off state", "components": [{"component_id": fixture["parts"]["R1"], "power": {"model": "specified_dissipation", "power_w": 0}, "source_note": "Explicit zero, not missing"}]}}, owner, 201)
    first = api.request(base+f"?rev={source_rev}", token=owner)
    assert len(first["scenarios"]) == 20 and not first["complete"]
    second = api.request(base+f"?rev={source_rev}&cursor="+first["next_cursor"], token=owner)
    assert len(second["scenarios"]) == 2 and second["complete"]
    api.request(base+f"?rev={source_rev-1}&cursor="+first["next_cursor"], token=owner, expected=422)
    commit([op("move_component", component_id=row["id"], position={"x": row["position"]["x"]+100000, "y": row["position"]["y"]}) for row in board["board"]["components"]])
    target_rev = board["revision"]
    path = base+f"/{source['scenario_id']}/rebind"
    review = api.request(path+"/preview", {"expected_rev": target_rev}, owner)
    assert review["can_rebind"] and review["total_changes"] > 20 and not review["complete"]
    rest = api.request(path+"/preview", {"expected_rev": target_rev, "cursor": review["next_cursor"]}, owner)
    assert rest["complete"] and rest["review_sha256"] == review["review_sha256"]
    api.request(base+f"/{sources[1]['scenario_id']}/rebind/preview", {"expected_rev": target_rev, "cursor": review["next_cursor"]}, owner, 422)
    body = {"expected_rev": target_rev, "review_token": review["review_token"], "acknowledge": True}
    api.request(path, body, expected=401)
    api.request(path, body, foreign, 404)
    api.request(path+"/preview", {"expected_rev": target_rev}, foreign, 404)
    api.request(base, token=foreign, expected=404)
    for value in (False, 1, "true"):
        api.request(path, {**body, "acknowledge": value}, owner, 422)
    api.request(path, {**body, "review_token": review["review_token"]+"tamper"}, owner, 409)
    api.request(base+f"/{sources[1]['scenario_id']}/rebind", body, owner, 409)
    # Fail at the actual transaction boundary after the new case is flushed.
    # A rollback must remove both the case and acknowledgement, not leave a
    # reusable case whose lineage was never saved.
    user_id = uuid.UUID(api.request("/auth/me", token=owner)["user_id"])
    with SessionLocal() as db:
        local = preview(db, uuid.UUID(bid), user_id, target_rev, uuid.UUID(source["scenario_id"]), settings.jwt_secret_key)
        try:
            with patch.object(db, "commit", side_effect=RuntimeError("owned QA commit failure")):
                confirm(db, uuid.UUID(bid), user_id, target_rev, uuid.UUID(source["scenario_id"]), local["review_token"], settings.jwt_secret_key)
        except RuntimeError:
            db.rollback()
        else:
            raise AssertionError("Transaction fault injection did not run")
    assert api.request(base+f"?rev={target_rev}", token=owner)["scenarios"] == []
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: api.request(path, body, owner, 201), range(4)))
    result = results[0]
    assert len({row["scenario_id"] for row in results}) == len({row["rebinding_id"] for row in results}) == 1
    assert result["scenario_id"] != source["scenario_id"] and result["inputs"] == source["inputs"] and result["input_sha256"] == source["input_sha256"]
    records = api.request(base+f"/{result['scenario_id']}/rebindings", token=owner)["records"]
    assert len(records) == 1 and records[0]["source_rev"] == source_rev and records[0]["target_rev"] == target_rev
    api.request(base+f"/{result['scenario_id']}/rebindings", token=foreign, expected=404)
    assert api.request(base+f"/{source['scenario_id']}?rev={source_rev}", token=owner)["inputs"] == source["inputs"]
    legacy_path = base+f"/{legacy['scenario_id']}/rebind"
    legacy_review = api.request(legacy_path+"/preview", {"expected_rev": target_rev}, owner)
    copied = api.request(legacy_path, {**body, "review_token": legacy_review["review_token"]}, owner, 201)
    assert copied["inputs"]["components"][0]["power"]["power_w"] == 0
    api.request(base+f"/{result['scenario_id']}/rebind/preview", {"expected_rev": target_rev}, owner, 422)
    commit([op("delete_component", component_id=extras[-1])])
    invalid = api.request(path+"/preview", {"expected_rev": board["revision"]}, owner)
    assert not invalid["can_rebind"] and invalid["review_token"] is None and invalid["issues"]
    api.request(path, body, owner, 409)
    api.request(path, {**body, "expected_rev": board["revision"]}, owner, 409)
    assert api.request(base+f"/{result['scenario_id']}/rebindings", token=owner)["records"] == records
    print(json.dumps({"status": "passed", "board_id": bid, "source_scenario_id": source["scenario_id"], "target_scenario_id": result["scenario_id"], "rebinding_id": result["rebinding_id"], "source_revision": source_rev, "target_revision": target_rev, "changes_reviewed": review["total_changes"], "atomic_rollback_concurrency_isolation_and_staleness": "passed"}, indent=2))


if __name__ == "__main__":
    main()
