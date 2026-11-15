"""Local-stack QA helpers; all identities and circuit data are created for tests."""
import json
import secrets
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import uuid


class Api:
    def __init__(self, base_url="http://127.0.0.1:8000"):
        if urlparse(base_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("QA account creation is restricted to a local stack")
        self.base_url = base_url.rstrip("/")

    def request(self, path, body=None, token=None, expected=200, binary=False, method=None, with_status=False, with_headers=False):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer "+token
        req = Request(self.base_url+path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method=method)
        try:
            response = urlopen(req, timeout=60)
        except HTTPError as error:
            response = error
        with response:
            status = response.status
            response_headers = {key.lower(): value for key, value in response.headers.items()}
            raw = response.read()
        allowed = (expected,) if isinstance(expected, int) else expected
        if status not in allowed:
            private_response=path.startswith("/auth/") or path.split("?",1)[0].endswith("/approve")
            detail = "authentication response omitted" if private_response else raw.decode(errors="replace")
            raise AssertionError(f"{path}: HTTP {status}: {detail}")
        data = raw if binary else json.loads(raw) if raw else None
        return (status, data, response_headers) if with_headers else (status, data) if with_status else data

    def register(self):
        name = "analysis_lifecycle_"+uuid.uuid4().hex[:12]
        return self.request("/auth/register", {"username": name, "email": name+"@example.com", "display_name": "Analysis lifecycle QA", "password": secrets.token_urlsafe(32)}, expected=201)["access_token"]


def create_fixture(api, owner):
    request = api.request
    project = request("/projects", {"name": "Analysis lifecycle fixture"}, owner, 201)
    saved = request(f"/projects/{project['project_id']}/boards", {"name": "Owned RC fixture", "width_nm": 60000000, "height_nm": 40000000}, owner, 201)
    bid, revision_id = saved["board_id"], saved["revision_id"]
    nets = {name: str(uuid.uuid4()) for name in ("IN", "OUT", "GND")}
    parts = {name: str(uuid.uuid4()) for name in ("V1", "R1", "C1")}

    def op(kind, **values):
        return {"operation_id": str(uuid.uuid4()), "type": kind, "payload": values}

    def commit(operations):
        nonlocal revision_id
        result = request(f"/boards/{bid}/commits", {"base_revision_id": revision_id, "client_commit_id": str(uuid.uuid4()), "operations": operations}, owner, 201)
        revision_id = result["revision_id"]
        return request(f"/boards/{bid}", token=owner)

    commands = [op("create_net", net_id=value, name=name) for name, value in nets.items()]
    for index, (name, kind, value) in enumerate((("V1", "voltage_source", "5V"), ("R1", "resistor", "1k"), ("C1", "capacitor", "100nF"))):
        definition = next(row for row in saved["board"]["component_definitions"] if row["generic_type"] == kind)
        footprint = next(row for row in saved["board"]["footprint_definitions"] if row["name"].startswith(kind+"_"))
        commands.append(op("place_component", component_id=parts[name], definition_id=definition["id"], footprint_id=footprint["id"], reference=name, value=value, position={"x": 10000000+index*10000000, "y": 10000000}))
    saved = commit(commands)
    assignments = {"V1": ["IN", "GND"], "R1": ["IN", "OUT"], "C1": ["OUT", "GND"]}
    commands, elements = [], []
    for component in saved["board"]["components"]:
        definition = next(row for row in saved["board"]["component_definitions"] if row["id"] == component["definition_id"])
        pins = definition["pins"]
        for terminal in (row for row in saved["board"]["terminals"] if row["component_id"] == component["id"]):
            pin_index = next(index for index, pin in enumerate(pins) if pin["id"] == terminal["pin_id"])
            commands.append(op("assign_pad_to_net", terminal_id=terminal["id"], net_id=nets[assignments[component["reference"]][pin_index]]))
        model = definition["generic_type"]
        elements.append({"component_id": component["id"], "positive_pin_id": pins[0]["id"], "negative_pin_id": pins[1]["id"], "model": model, "source_note": "Explicit ideal QA primitive", **({"waveform_v": {"kind": "dc", "value": 5}, "ac_magnitude_v": 1} if model == "voltage_source" else {"resistance_ohm": 1000} if model == "resistor" else {"capacitance_f": 1e-7})})
    saved = commit(commands)
    scenario = request(f"/assistant/boards/{bid}/scenarios", {"expected_rev": saved["revision"], "inputs": {"name": "Explicit ideal RC", "spice": {"reference_net_id": nets["GND"], "elements": elements, "observe_net_ids": [nets["IN"], nets["OUT"]], "observe_voltage_source_ids": [parts["V1"]]}}}, owner, 201)
    return {"board_id": bid, "project_id": project["project_id"], "rev": saved["revision"], "scenario_id": scenario["scenario_id"], "parts": parts, "nets": nets}


def submission(fixture, analysis):
    return {"client_request_id": str(uuid.uuid4()), "expected_rev": fixture["rev"], "scenario_id": fixture["scenario_id"], "run": {"analysis": analysis}}
