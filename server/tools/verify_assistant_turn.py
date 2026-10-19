"""Run a real configured-provider turn through API, Redis worker and PostgreSQL.

Creates isolated QA data. Never reads or prints provider credentials. Requires
the API and assistant worker to be running with an accessible configured model.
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
    parser.add_argument("--timeout", type=int, default=150)
    args = parser.parse_args()
    token = None

    def request(path, body=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = Request(args.base_url.rstrip("/") + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        try:
            with urlopen(req, timeout=60) as response:
                return json.load(response)
        except HTTPError as error:
            raise RuntimeError(f"{path}: HTTP {error.code}: {error.read().decode()}") from error

    identifier = "assistant_model_qa_" + uuid.uuid4().hex[:12]
    account = request("/auth/register", {"email": identifier + "@example.com", "username": identifier, "display_name": "Assistant provider QA", "password": secrets.token_urlsafe(32)})
    token = account["access_token"]
    capabilities = request("/assistant/capabilities")
    if not capabilities["ready"]:
        raise RuntimeError("Provider not ready: " + capabilities["error_code"])
    project = request("/projects", {"name": "Assistant provider end-to-end QA"})
    board = request(f"/projects/{project['project_id']}/boards", {"name": "Provider evidence verification", "width_nm": 63000000, "height_nm": 41000000})
    session = request("/assistant/sessions", {"board_id": board["board_id"], "expected_rev": board["revision"], "provider_consent": True})
    path = f"/assistant/sessions/{session['session_id']}"
    message = request(path + "/messages", {"client_request_id": str(uuid.uuid4()), "expected_rev": board["revision"], "text": "Use get_board_overview and get_design_constraints to inspect this saved board. How many components and nets does it contain, and what is its minimum trace width? Cite the actual tool call IDs. Do not infer electrical functionality or readiness."})
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        history = request(path)
        turn = next(item for item in history["messages"] if item["message_id"] == message["message_id"])
        if turn["status"] not in {"pending", "running"}:
            break
        time.sleep(1)
    else:
        raise RuntimeError("Assistant worker did not finish before the verification deadline")
    if turn["status"] != "completed":
        raise RuntimeError(f"Assistant turn ended as {turn['status']}: {turn['error_code']}")
    evidence = request(path + f"/messages/{message['message_id']}/evidence")["runs"]
    by_call = {item["call_id"]: item for item in evidence}
    tools = {item["tool"] for item in evidence}
    assert {"get_board_overview", "get_design_constraints"} <= tools, tools
    response = turn["response"]
    assert response["board_id"] == board["board_id"] and response["rev"] == board["revision"]
    assert response["evidence_ids"] and set(response["evidence_ids"]) <= set(by_call)
    for item in evidence:
        assert item["result"]["rev"] == board["revision"]
        assert item["result"]["board_id"] == board["board_id"]
    overview = next(item["result"]["data"] for item in evidence if item["tool"] == "get_board_overview")
    assert overview["components"] == 0 and overview["nets"] == 0
    print(json.dumps({"status": "passed", "provider": capabilities["provider"], "model": capabilities["model"], "board_id": board["board_id"], "session_id": session["session_id"], "message_id": message["message_id"], "tools": sorted(tools), "usage": turn["usage"], "answer": response["answer_markdown"]}, indent=2))


if __name__ == "__main__":
    main()
