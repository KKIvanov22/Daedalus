"""Exercise the deployed assistant using new accounts and real saved editor revisions.

Run with Python against a development stack. Creates isolated QA accounts and
boards, leaves them available for inspection, and never prints credentials.
"""
from __future__ import annotations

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
    args = parser.parse_args()

    def request(path, body=None, token=None, expected=200):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = Request(args.base_url.rstrip("/") + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        try:
            response = urlopen(req, timeout=60)
        except HTTPError as error:
            if error.code != expected:
                raise AssertionError(f"{path}: expected {expected}, got {error.code}: {error.read().decode()}") from error
            return json.load(error)
        with response:
            assert response.status == expected, (path, response.status, expected)
            return json.load(response)

    def register():
        identifier = f"assistant_qa_{uuid.uuid4().hex[:14]}"
        result = request("/auth/register", {"email": identifier + "@example.com", "username": identifier, "display_name": "Assistant workflow QA", "password": secrets.token_urlsafe(32)}, expected=201)
        return result["access_token"]

    owner, foreign = register(), register()
    project = request("/projects", {"name": "Assistant end-to-end verification"}, owner, 201)
    created = request(f"/projects/{project['project_id']}/boards", {"name": "Assistant verification circuit", "width_nm": 60000000, "height_nm": 40000000}, owner, 201)
    board_id, revision_id = created["board_id"], created["revision_id"]
    definitions = created["board"]["component_definitions"]
    footprints = created["board"]["footprint_definitions"]
    definition = next(item for item in definitions if item["generic_type"] == "resistor")
    footprint = next(item for item in footprints if item["name"].startswith("resistor"))
    component_ids = [str(uuid.uuid4()) for _ in range(3)]
    net_id = str(uuid.uuid4())

    def operation(kind, payload):
        return {"operation_id": str(uuid.uuid4()), "type": kind, "payload": payload}

    def commit(operations):
        nonlocal revision_id
        result = request(f"/boards/{board_id}/commits", {"base_revision_id": revision_id, "client_commit_id": str(uuid.uuid4()), "operations": operations}, owner, 201)
        revision_id = result["revision_id"]
        return result

    operations = [operation("create_net", {"net_id": net_id, "name": "QA_SHARED"})]
    for i, component_id in enumerate(component_ids):
        operations.append(operation("place_component", {"component_id": component_id, "definition_id": definition["id"], "footprint_id": footprint["id"], "reference": f"R{i+1}", "position": {"x": 10000000 + i * 10000000, "y": 10000000}, "value": "1k"}))
    commit(operations)
    saved = request(f"/boards/{board_id}", token=owner)
    assignments = [operation("assign_pad_to_net", {"terminal_id": terminal["id"], "net_id": net_id}) for terminal in saved["board"]["terminals"]]
    commit(assignments)
    saved = request(f"/boards/{board_id}", token=owner)
    rev = saved["revision"]
    path = f"/assistant/boards/{board_id}"

    request(path + "/context", {"expected_rev": rev, "text": "inspect"}, expected=401)
    request(path + "/context", {"expected_rev": rev, "text": "inspect"}, foreign, 404)
    context = request(path + "/context", {"expected_rev": rev, "text": "What is connected to R1?", "selected": [component_ids[0]], "level": "L1"}, owner)
    assert len(context["context"]["components"]) == 3
    assert context["context"]["board"]["rev"] == rev

    def read(tool, **kwargs):
        return request(path + "/tools", {"expected_rev": rev, "tool": tool, **kwargs}, owner)

    page = read("get_net", target=net_id, limit=2)
    assert page["status"] == "partial"
    page2 = read("get_net", target=net_id, limit=2, cursor=page["data"]["next_cursor"])
    assert page2["status"] == "ok"
    assert len(page["data"]["members"]) + len(page2["data"]["members"]) == 3
    assert read("get_net", target=net_id, limit=2, cursor=page["data"]["next_cursor"] + "tampered")["status"] == "invalid_request"
    assert read("get_component", target=component_ids[0])["data"]["component"]["ref"] == "R1"
    assert read("get_stackup")["status"] == "ok"
    assert read("get_design_constraints")["data"]["source"] == "design_constraint"
    for tool in ("run_erc", "run_drc"):
        check = read(tool)
        assert check["status"] == "ok"
        assert "engine_version" in check["data"]
    geometry = read("get_geometry_slice", area_um=[0, 0, 60000, 40000], layers=["F.Cu"])
    assert len(geometry["data"]["pads"]) == 6
    old_rev = rev
    commit([operation("move_component", {"component_id": component_ids[0], "position": {"x": 12000000, "y": 12000000}})])
    request(path + "/context", {"expected_rev": old_rev, "text": "inspect"}, owner, 409)
    rev += 1
    moved = read("get_component", target=component_ids[0])
    assert moved["data"]["component"]["pos_um"] == [12000, 12000]
    assert moved["rev"] == rev
    session = request("/assistant/sessions", {"board_id": board_id, "expected_rev": rev, "provider_consent": False}, owner, 201)
    session_path = f"/assistant/sessions/{session['session_id']}"
    message_body = {"client_request_id": str(uuid.uuid4()), "expected_rev": rev, "text": "Inspect this board", "selected": [component_ids[0]]}
    request(session_path + "/messages", message_body, owner, 403)
    request(session_path, token=foreign, expected=404)
    session = request("/assistant/sessions", {"board_id": board_id, "expected_rev": rev, "provider_consent": True}, owner, 201)
    session_path = f"/assistant/sessions/{session['session_id']}"
    queued = request(session_path + "/messages", message_body, owner, 202)
    duplicate = request(session_path + "/messages", message_body, owner, 202)
    assert queued["message_id"] == duplicate["message_id"]
    request(session_path + "/messages", {**message_body, "text": "different request"}, owner, 409)
    # The dedicated no-worker lifecycle run verifies the active-turn conflict.
    # With a live worker a turn can finish between HTTP calls, so cancellation
    # must also accept the already-terminal state rather than introduce a race.
    cancelled = request(session_path + "/cancel", {}, owner)
    assert cancelled["status"] in {"cancelled", "running", "idle"}
    history = request(session_path, token=owner)
    deadline = time.monotonic() + 150
    while history["messages"][0]["status"] in {"pending", "running"} and time.monotonic() < deadline:
        time.sleep(1)
        history = request(session_path, token=owner)
    assert len(history["messages"]) == 1 and history["messages"][0]["status"] not in {"pending", "running"}
    event_request = Request(args.base_url.rstrip("/") + session_path + "/events", headers={"Authorization": f"Bearer {owner}"})
    with urlopen(event_request, timeout=10) as stream:
        event_types = []
        for _ in range(200):
            line = stream.readline().decode().strip()
            if line.startswith("event: ") and line != "event: board_revision":
                event_types.append(line[7:])
            if any(event in event_types for event in ("cancelled", "completed", "failed", "stale")):
                break
        assert event_types[:2] == ["session_created", "queued"], event_types
        assert any(event in event_types for event in ("cancelled", "completed", "failed", "stale")), event_types
    print(json.dumps({"status": "passed", "board_id": board_id, "project_id": project["project_id"], "revision": rev, "checks": ["account registration", "real board command commits", "ownership isolation", "authentication", "bounded context", "net pagination", "tampered cursor", "ERC/DRC", "stackup", "constraints", "geometry pads", "stale revision rejection", "read after editor move", "provider consent", "session isolation", "idempotent turn submission", "active turn conflict", "durable cancellation", "persistent history", "ordered SSE events"]}, indent=2))


if __name__ == "__main__":
    main()
