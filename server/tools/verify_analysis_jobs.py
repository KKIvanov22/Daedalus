"""Real API/worker/PostgreSQL/artifact workflow using isolated QA accounts.

No provider calls or credentials are printed. Requires the analysis worker.
"""
import argparse
import math
import gzip
import hashlib
import json
import secrets
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    def request(path, body=None, token=None, expected=200, binary=False):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer "+token
        req = Request(args.base_url.rstrip("/")+path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        try:
            response = urlopen(req, timeout=60)
        except HTTPError as error:
            if error.code != expected:
                raise AssertionError(f"{path}: HTTP {error.code}: {error.read().decode()}") from error
            return json.load(error)
        with response:
            assert response.status == expected, (path, response.status, expected)
            return response.read() if binary else json.load(response)

    def register():
        suffix = "solver_qa_"+uuid.uuid4().hex[:14]
        return request("/auth/register", {"username": suffix, "email": suffix+"@example.com", "display_name": "Durable solver QA", "password": secrets.token_urlsafe(32)}, expected=201)["access_token"]

    owner, foreign = register(), register()
    project = request("/projects", {"name": "Real solver jobs QA"}, owner, 201)
    saved = request(f"/projects/{project['project_id']}/boards", {"name": "RC network", "width_nm": 60000000, "height_nm": 40000000}, owner, 201)
    bid, revision_id = saved["board_id"], saved["revision_id"]
    nets = {name: str(uuid.uuid4()) for name in ("IN", "OUT", "GND")}
    parts = {name: str(uuid.uuid4()) for name in ("V1", "R1", "C1")}

    def op(kind, **values):
        return {"operation_id": str(uuid.uuid4()), "type": kind, "payload": values}

    def commit(operations):
        nonlocal revision_id
        board = request(f"/boards/{bid}/commits", {"base_revision_id": revision_id, "client_commit_id": str(uuid.uuid4()), "operations": operations}, owner, 201)
        revision_id = board["revision_id"]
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
        elements.append({"component_id": component["id"], "positive_pin_id": pins[0]["id"], "negative_pin_id": pins[1]["id"], "model": definition["generic_type"], "source_note": "Explicit ideal RC QA model, not a datasheet", **({"waveform_v": {"kind": "dc", "value": 5}, "ac_magnitude_v": 1} if definition["generic_type"] == "voltage_source" else {"resistance_ohm": 1000} if definition["generic_type"] == "resistor" else {"capacitance_f": 1e-7})})
    saved = commit(commands)
    rev = saved["revision"]
    path = f"/assistant/boards/{bid}"
    scenario = request(path+"/scenarios", {"expected_rev": rev, "inputs": {"name": "Ideal RC", "spice": {"reference_net_id": nets["GND"], "elements": elements, "observe_net_ids": [nets["IN"], nets["OUT"]], "observe_voltage_source_ids": [parts["V1"]]}}}, owner, 201)
    sid = scenario["scenario_id"]

    def submission(analysis):
        return {"client_request_id": str(uuid.uuid4()), "expected_rev": rev, "scenario_id": sid, "run": {"analysis": analysis}}

    def wait(job):
        deadline = time.monotonic()+120
        while time.monotonic() < deadline:
            current = request("/assistant/analyses/"+job["job_id"], token=owner)
            if current["status"] not in {"pending", "running"}:
                assert current["status"] == "completed", (current["status"], current["error_code"])
                return current
            time.sleep(1)
        raise AssertionError("Durable analysis did not complete")

    initial = submission({"kind": "op"})
    request(path+"/analyses", initial, expected=401)
    request(path+"/analyses", initial, foreign, 404)
    first = request(path+"/analyses", initial, owner, 202)
    assert request(path+"/analyses", initial, owner, 202)["job_id"] == first["job_id"]
    request(path+"/analyses", {**initial, "run": {"analysis": {"kind": "tran", "step_s": .001, "stop_s": .1}}}, owner, 409)
    first = wait(first)
    job_path = "/assistant/analyses/"+first["job_id"]
    request(job_path, token=foreign, expected=404)
    request(job_path+"/events", token=foreign, expected=404)
    request(job_path+"/artifact", token=foreign, expected=404)
    raw = request(job_path+"/artifact", token=owner, binary=True)
    artifact = json.loads(gzip.decompress(raw))
    assert artifact["binding"]["input_sha256"] == first["input_sha256"]
    output = next(row for row in first["summary"]["signals"] if row["id"] == nets["OUT"])
    assert abs(output["summary"]["last"]-5) < 1e-10
    events = request(job_path+"/events", token=owner)["events"]
    assert [row["sequence"] for row in events] == list(range(1, len(events)+1))
    assert events[-1]["type"] == "completed"
    cached = wait(request(path+"/analyses", submission({"kind": "op"}), owner, 202))
    assert cached["cache_hit"] and cached["compute_milliseconds"] == 0
    assert hashlib.sha256(request("/assistant/analyses/"+cached["job_id"]+"/artifact", token=owner, binary=True)).digest() == hashlib.sha256(raw).digest()
    report = [{"analysis": "op", "job_id": first["job_id"], "cache_reuse_job_id": cached["job_id"]}]
    for analysis in ({"kind": "dc", "source_component_id": parts["V1"], "start": 0, "stop": 5, "step": 1}, {"kind": "ac", "start_hz": 10, "stop_hz": 100000, "points_per_decade": 5}, {"kind": "tran", "step_s": .00001, "stop_s": .001}):
        submitted = submission(analysis)
        if analysis["kind"] == "tran":
            pulse_elements = json.loads(json.dumps(elements))
            pulse_source = next(row for row in pulse_elements if row["model"] == "voltage_source")
            pulse_source["waveform_v"] = {"kind": "pulse", "initial": 0, "pulsed": 5, "delay_s": .0001, "rise_s": .000001, "fall_s": .000001, "width_s": .002, "period_s": .004}
            pulse_scenario = request(path+"/scenarios", {"expected_rev": rev, "inputs": {"name": "RC step response", "spice": {"reference_net_id": nets["GND"], "elements": pulse_elements, "observe_net_ids": [nets["IN"], nets["OUT"]], "observe_voltage_source_ids": [parts["V1"]]}}}, owner, 201)
            submitted["scenario_id"] = pulse_scenario["scenario_id"]
        current = wait(request(path+"/analyses", submitted, owner, 202))
        summary = current["summary"]
        signal = next(row for row in summary["signals"] if row["id"] == nets["OUT"])
        body = {"signal_id": signal["signal_id"], "start": summary["axis"]["start"], "stop": summary["axis"]["stop"], "max_points": 20, "representation": "magnitude" if analysis["kind"] == "ac" else "real"}
        window_path = "/assistant/analyses/"+current["job_id"]+"/window"
        request(window_path, body, foreign, 404)
        window = request(window_path, body, owner)
        assert len(window["points"]) <= 20
        if analysis["kind"] == "dc":
            assert all(abs(x-value) < 1e-10 for x, value in window["points"])
        elif analysis["kind"] == "ac":
            assert all(abs(value-abs(1/(1+1j*2*math.pi*x*.0001))) < 1e-9 for x, value in window["points"])
        else:
            tau, rise, delay, t = .0001, .000001, .0001, window["points"][-1][0]
            expected = 5*(1-tau/rise*math.expm1(rise/tau)*math.exp(-(t-delay)/tau))
            assert abs(window["points"][-1][1]-expected) < 1e-4
            assert window["summary"]["min"]["value"] == 0
        request(window_path, {**body, "signal_id": "net:foreign:V"}, owner, 422)
        report.append({"analysis": analysis["kind"], "job_id": current["job_id"], "samples": summary["axis"]["samples"], "window_points": len(window["points"])})
    page = request(path+f"/analyses?rev={rev}&limit=2", token=owner)
    assert len(page["jobs"]) == 2 and page["next_cursor"]
    page2 = request(path+f"/analyses?rev={rev}&limit=2&before={page['next_cursor']}", token=owner)
    assert not {row["job_id"] for row in page["jobs"]} & {row["job_id"] for row in page2["jobs"]}
    commit([op("move_component", component_id=parts["R1"], position={"x": 21000000, "y": 10000000})])
    request(path+"/analyses", submission({"kind": "op"}), owner, 409)
    assert request(path+"/analyses", initial, owner, 202)["job_id"] == first["job_id"]
    assert request(job_path, token=owner)["rev"] == rev
    print(json.dumps({"status": "passed", "board_id": bid, "revision": rev, "scenario_id": sid, "checks": report}, indent=2))


if __name__ == "__main__":
    main()
