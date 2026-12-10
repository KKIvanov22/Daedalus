"""Exercise bounded assistant reads through the running, authenticated API.

The benchmark imports a deterministic synthetic KiCad board through the public
API. It creates a temporary owner and project unless an existing API bearer is
provided through PCB_SCOPE_BENCHMARK_BEARER. Reports never retain access or
refresh tokens. No inference provider or solver is called.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import random
import re
import secrets
import statistics
import subprocess
import threading
import time
import uuid
from pathlib import Path

import httpx
if __package__:
    from tools.saved_board_load_report_schema import validate_saved_board_load_report
else:
    from saved_board_load_report_schema import validate_saved_board_load_report

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "docs/assistant/scope_benchmark.manifest.json"
_MEMORY_USAGE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(B|KB|MB|GB|KiB|MiB|GiB)\s*/")
_MEMORY_MULTIPLIER = {"B": 1, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3}


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def kicad_fixture(components: int, topology: str, seed: int) -> tuple[bytes, str, str, int]:
    """Return a bounded two-pin-per-component synthetic KiCad source."""
    if type(components) is not int or not 4 <= components <= 10_000 or components % 4:
        raise ValueError("components must be a multiple of four from 4 through 10,000")
    if topology not in {"local_islands", "shared_return"}:
        raise ValueError("topology must be local_islands or shared_return")
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("seed must be an unsigned 32-bit integer")

    island_count = components // 4
    lines = [
        "(kicad_pcb (version 20240108) (generator \"daedalus-scope-benchmark\")",
        "  (general (thickness 1.6))",
        "  (paper \"A4\")",
        "  (layers (0 \"F.Cu\" signal) (31 \"B.Cu\" signal) (44 \"Edge.Cuts\" user))",
        "  (setup)",
    ]
    net_numbers: dict[str, int] = {}
    next_net = 1
    for island in range(island_count):
        name = f"Input_{island}"
        net_numbers[name] = next_net
        lines.append(f"  (net {next_net} \"{name}\")")
        next_net += 1
        if topology == "local_islands":
            name = f"Output_{island}"
            net_numbers[name] = next_net
            lines.append(f"  (net {next_net} \"{name}\")")
            next_net += 1
    if topology == "shared_return":
        return_number = next_net
        net_numbers["Shared_Return"] = return_number
        lines.append(f"  (net {return_number} \"Shared_Return\")")
    else:
        return_number = net_numbers["Output_0"]

    board_mm = math.ceil(math.sqrt(components)) * 5 + 10
    lines.extend([
        f"  (gr_rect (start 0.5 0.5) (end {board_mm - 0.5} {board_mm - 0.5}) (stroke (width 0.05) (type default)) (fill none) (layer \"Edge.Cuts\"))",
    ])

    columns = math.ceil(math.sqrt(components))
    for index in range(components):
        island = index // 4
        input_name = f"Input_{island}"
        output_name = "Shared_Return" if topology == "shared_return" else f"Output_{island}"
        x_mm = 5 + (index % columns) * 5
        y_mm = 5 + (index // columns) * 5
        lines.extend([
            f"  (footprint \"R_0603_1608Metric\" (layer \"F.Cu\") (at {x_mm} {y_mm})",
            f"    (property \"Reference\" \"R{index + 1}\" (at {x_mm} {y_mm - 1} 0) (layer \"F.SilkS\") (effects (font (size 0.5 0.5) (thickness 0.08))))",
            f"    (property \"Value\" \"100\" (at {x_mm} {y_mm + 1} 0) (layer \"F.Fab\") (effects (font (size 0.5 0.5) (thickness 0.08))))",
            "    (pad \"1\" smd rect (at -0.5 0) (size 0.6 0.8) (layers \"F.Cu\" \"F.Paste\" \"F.Mask\")",
            f"      (net {net_numbers[input_name]} \"{input_name}\"))",
            "    (pad \"2\" smd rect (at 0.5 0) (size 0.6 0.8) (layers \"F.Cu\" \"F.Paste\" \"F.Mask\")",
            f"      (net {net_numbers[output_name]} \"{output_name}\")))",
        ])
    lines.append(")")
    source = ("\n".join(lines) + "\n").encode("utf-8")
    selected_index = random.Random(seed).randrange(components)
    target_number = return_number if topology == "shared_return" else net_numbers["Input_0"]
    return source, f"R{selected_index + 1}", f"net/{target_number}", selected_index


def expected_membership_component_ids(canonical_board: dict, net_id: str) -> set[str]:
    """Derive the exact component set from saved pad-to-net assignments."""
    return {
        terminal["component_id"]
        for terminal in canonical_board["terminals"]
        if terminal["net_id"] == net_id
    }


def nearest_rank(samples: list[float], percentile: float) -> float:
    ordered = sorted(samples)
    return round(ordered[max(0, math.ceil(percentile * len(ordered)) - 1)], 6)


def measure(operation) -> tuple[dict, httpx.Response]:
    started = time.perf_counter_ns()
    response = operation()
    elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
    return {"status_code": response.status_code, "latency_ms": round(elapsed_ms, 6), "response_bytes": len(response.content)}, response


def distribution(samples: list[float]) -> dict:
    return {"samples_ms": samples, "median_ms": round(statistics.median(samples), 6), "p95_ms": nearest_rank(samples, 0.95), "max_ms": round(max(samples), 6)}


class DockerMemorySampler:
    def __init__(self, container: str):
        self.container = container
        self.image_id: str | None = None
        self.projection_cache_mib: int | None = None
        self.samples: list[int] = []
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()

    def start(self) -> None:
        inspected = subprocess.run(
            ["docker", "inspect", "--format", "{{.Image}}", self.container],
            capture_output=True,
            check=True,
            text=True,
            timeout=15,
        )
        self.image_id = inspected.stdout.strip()
        configured = subprocess.run(
            ["docker", "exec", self.container, ".venv/bin/python", "-c", "from server.core.config import settings; print(settings.assistant_projection_cache_mib)"],
            capture_output=True,
            check=True,
            text=True,
            timeout=15,
        )
        self.projection_cache_mib = int(configured.stdout.strip())
        def read_samples() -> None:
            while not self.stop_event.is_set():
                try:
                    result = subprocess.run(
                        ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", self.container],
                        capture_output=True,
                        check=True,
                        text=True,
                        timeout=15,
                    )
                    for line in result.stdout.splitlines():
                        match = _MEMORY_USAGE.match(line)
                        if match:
                            amount, unit = match.groups()
                            self.samples.append(round(float(amount) * _MEMORY_MULTIPLIER[unit]))
                except (OSError, subprocess.SubprocessError):
                    pass
                self.stop_event.wait(1)
        self.thread = threading.Thread(target=read_samples, name="docker-memory-sampler", daemon=True)
        self.thread.start()

    def stop(self) -> dict:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=10)
        if not self.samples:
            return {"container": self.container, "image_id": self.image_id, "sample_count": 0, "samples_bytes": [], "peak_bytes": None}
        return {"container": self.container, "image_id": self.image_id, "projection_cache_mib": self.projection_cache_mib, "sample_count": len(self.samples), "samples_bytes": self.samples, "peak_bytes": max(self.samples)}


def create_api_identity(client: httpx.Client) -> tuple[str, str | None, str, bool]:
    existing_bearer = os.environ.get("PCB_SCOPE_BENCHMARK_BEARER", "").strip()
    if existing_bearer:
        response = client.get("/auth/me", headers={"Authorization": f"Bearer {existing_bearer}"})
        if response.status_code != 200:
            raise RuntimeError(f"Provided evaluation bearer is not valid: HTTP {response.status_code}")
        return existing_bearer, None, response.json()["user_id"], False
    email_id = uuid.uuid4().hex
    response = client.post("/auth/register", json={
        "email": f"scope-load-{email_id}@example.com",
        "username": f"scope_load_{email_id[:24]}",
        "display_name": "Synthetic Scope Load Evaluation",
        "password": secrets.token_urlsafe(32),
    })
    if response.status_code != 201:
        raise RuntimeError(f"Temporary evaluation account registration failed: HTTP {response.status_code}")
    payload = response.json()
    return payload["access_token"], payload["refresh_token"], payload["user"]["user_id"], True


def authenticated_request(client: httpx.Client, session: dict[str, str | None], method: str, url: str, **kwargs) -> httpx.Response:
    response = client.request(method, url, **kwargs)
    refresh_token = session.get("refresh_token")
    if response.status_code != 401 or not refresh_token:
        return response
    refreshed = client.post("/auth/refresh", json={"refresh_token": refresh_token})
    if refreshed.status_code != 200:
        return response
    tokens = refreshed.json()
    session["refresh_token"] = tokens["refresh_token"]
    client.headers["Authorization"] = f"Bearer {tokens['access_token']}"
    return client.request(method, url, **kwargs)


def run(base_url: str, manifest_path: Path, *, components: int | None = None, topology: str = "shared_return", seed: int | None = None, timeout: float = 180, retain_project: bool = False, memory_container: str | None = None) -> dict:
    manifest_raw = manifest_path.read_bytes()
    manifest = json.loads(manifest_raw)
    count = manifest["components"] if components is None else components
    sample_seed = manifest["audit_seeds"][0] if seed is None else seed
    if topology not in manifest["topologies"]:
        raise ValueError("topology must be declared in the frozen scope manifest")
    source, selected_ref, target_path, selected_index = kicad_fixture(count, topology, sample_seed)
    if retain_project and not os.environ.get("PCB_SCOPE_BENCHMARK_BEARER", "").strip():
        raise ValueError("--retain-project requires PCB_SCOPE_BENCHMARK_BEARER from the signed-in browser account")
    filename = f"scope-load-{topology}-{sample_seed}.kicad_pcb"
    net_id = str(uuid.uuid5(uuid.uuid5(uuid.NAMESPACE_URL, f"daedalus:kicad:{filename}:{sha256(source)}"), target_path))
    component_namespace = uuid.uuid5(uuid.NAMESPACE_URL, f"daedalus:kicad:{filename}:{sha256(source)}")
    selected_id = str(uuid.uuid5(component_namespace, f"component/{selected_index}"))

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, follow_redirects=False) as client:
        access_token, refresh_token, owner_id, temporary_owner = create_api_identity(client)
        client.headers.update({"Authorization": f"Bearer {access_token}"})
        auth_session = {"refresh_token": refresh_token}
        project_response = authenticated_request(client, auth_session, "POST", "/projects", json={
            "name": f"Scope load evaluation {sample_seed}",
            "description": f"Temporary synthetic API load study ({count} components, {topology}); no engineering claims.",
        })
        if project_response.status_code != 201:
            if auth_session["refresh_token"]:
                client.post("/auth/logout", json={"refresh_token": auth_session["refresh_token"]})
            raise RuntimeError(f"Temporary evaluation project creation failed: HTTP {project_response.status_code}")
        project_id = project_response.json()["project_id"]
        project_deleted = False
        board_id = None
        memory_sampler = DockerMemorySampler(memory_container) if memory_container else None
        memory_metrics = None
        cleanup_errors = []
        try:
            if memory_sampler:
                memory_sampler.start()
            workflow_started = time.perf_counter_ns()
            started = time.perf_counter_ns()
            import_response = authenticated_request(client, auth_session, "POST",
                f"/projects/{project_id}/imports",
                content=source,
                headers={"Content-Type": "application/octet-stream", "X-Source-Filename": filename},
                timeout=max(timeout, 600),
            )
            import_ms = round((time.perf_counter_ns() - started) / 1_000_000, 6)
            if import_response.status_code != 201:
                raise RuntimeError(f"Synthetic board import failed: HTTP {import_response.status_code}")
            imported = import_response.json()
            board_id = imported["board_id"]

            first_get, first_response = measure(lambda: authenticated_request(client, auth_session, "GET", f"/boards/{board_id}", timeout=max(timeout, 600)))
            if first_response.status_code != 200:
                raise RuntimeError(f"Initial owned board read failed: HTTP {first_response.status_code}")
            etag = first_response.headers.get("ETag")
            if not etag:
                raise RuntimeError("The saved board read did not return an ETag")
            snapshot = first_response.json()
            if snapshot["board_id"] != board_id or len(snapshot["board"]["components"]) != count:
                raise RuntimeError("Saved board identity/component count differs from the frozen load case")
            conditional_get, conditional_response = measure(lambda: authenticated_request(client, auth_session, "GET", f"/boards/{board_id}", headers={"If-None-Match": etag}))
            if conditional_response.status_code != 304 or conditional_response.content:
                raise RuntimeError("Conditional board reload did not return an empty 304 response")

            editor_load, editor_response = measure(lambda: authenticated_request(client, auth_session, "GET", f"/boards/{board_id}/editor", timeout=max(timeout, 600)))
            if editor_response.status_code != 200:
                raise RuntimeError(f"Authenticated editor board load failed: HTTP {editor_response.status_code}")
            editor_payload = editor_response.json()
            if len(editor_payload["canonical_document"]["components"]) != count or editor_payload["board"]["board_id"] != board_id:
                raise RuntimeError("Editor load differs from the saved synthetic board")

            contexts = {}
            context_revision_and_selection = True
            for level in ("L0", "L1"):
                payload = {"expected_rev": 1, "text": "Inspect this synthetic scope; report only declared connectivity.", "selected": [selected_id] if level == "L1" else [], "level": level, "hops": 1, "max_nodes": manifest["graph_nodes"]}
                contexts[level], response = measure(lambda payload=payload: authenticated_request(client, auth_session, "POST", f"/assistant/boards/{board_id}/context", json=payload))
                if response.status_code != 200:
                    raise RuntimeError(f"Authenticated {level} context request failed: HTTP {response.status_code}")
                body = response.json()
                context_revision_matches = body["context"]["board"]["rev"] == payload["expected_rev"]
                selection_matches = body["context"]["query"]["selected"] == payload["selected"]
                if body["overview"]["components"] != count or not context_revision_matches or not selection_matches:
                    raise RuntimeError(f"{level} context is not bound to the saved synthetic snapshot/selection")
                context_revision_and_selection = context_revision_and_selection and context_revision_matches and selection_matches
                contexts[level]["response_bytes"] = len(response.content)

            overview_metrics, overview_response = measure(lambda: authenticated_request(client, auth_session, "POST", f"/assistant/boards/{board_id}/tools", json={"expected_rev": 1, "tool": "get_board_overview"}))
            if overview_response.status_code != 200 or overview_response.json()["data"]["components"] != count:
                raise RuntimeError("Authenticated overview tool returned the wrong saved component count")

            page_samples = []
            seen = set()
            cursor = None
            total_members = None
            expected_member_ids = expected_membership_component_ids(snapshot["board"], net_id)
            expected_members = len(expected_member_ids)
            if expected_members == 0:
                raise RuntimeError("The fixture's saved canonical board has no members for the target net")
            expected_pages = math.ceil(expected_members / manifest["membership_page_size"])
            while True:
                request = {"expected_rev": 1, "tool": "get_net", "target": net_id, "limit": manifest["membership_page_size"], "cursor": cursor}
                sample, response = measure(lambda request=request: authenticated_request(client, auth_session, "POST", f"/assistant/boards/{board_id}/tools", json=request))
                if response.status_code != 200:
                    raise RuntimeError(f"Authenticated membership page failed: HTTP {response.status_code}")
                result = response.json()
                if result["status"] not in {"ok", "partial"}:
                    raise RuntimeError(f"Membership page returned status {result['status']}")
                data = result["data"]
                total_members = data["total_members"]
                page_samples.append(sample["latency_ms"])
                members = data["members"]
                ids = [row["uid"] for row in members]
                if seen.intersection(ids):
                    raise RuntimeError("Signed membership cursor repeated a component across pages")
                seen.update(ids)
                if data["complete"]:
                    if data["next_cursor"] is not None:
                        raise RuntimeError("Completed membership page returned a cursor")
                    break
                cursor = data["next_cursor"]
                if not cursor or not members or len(page_samples) > expected_pages + 1:
                    raise RuntimeError("Membership cursor failed to make bounded progress")

            if total_members != expected_members or seen != expected_member_ids or len(page_samples) != expected_pages:
                raise RuntimeError("Paged membership did not return the exact unique expected scope")
            end_to_end_ms = round((time.perf_counter_ns() - workflow_started) / 1_000_000, 6)

            report = {
                "schema": "assistant_saved_board_api_load/1",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "interpretation": "One synthetic saved-board HTTP/API run against the running Docker services; browser UI interaction was not exercised. No provider, solver, external catalog, or model response was used.",
                "manifest_sha256": sha256(manifest_raw),
                "dataset": {"components": count, "terminals_expected": count * 2, "topology": topology, "seed": sample_seed, "source_filename": filename, "source_bytes": len(source), "source_sha256": sha256(source)},
                "scope": {"owner_user_id": owner_id, "owner_kind": "registered_evaluation_account" if temporary_owner else "existing_bearer", "project_id": project_id, "board_id": board_id, "revision": 1, "saved_component_count": len(snapshot["board"]["components"]), "selected_reference": selected_ref, "membership_target": "Shared_Return" if topology == "shared_return" else "Input_0", "membership_members": total_members, "membership_pages": len(page_samples)},
                "measurements": {"import": {"status_code": import_response.status_code, "latency_ms": import_ms, "response_bytes": len(import_response.content)}, "saved_board_workflow": {"sample_latency_ms": end_to_end_ms, "from_import_request_through_complete_membership_paging": True}, "initial_owned_board_read": first_get, "etag_conditional_reload": conditional_get, "editor_board_load": editor_load, "L0_context": contexts["L0"], "selected_L1_context": contexts["L1"], "overview_tool": overview_metrics, "membership_page_latency": distribution(page_samples)},
                "correctness": {"saved_count": len(snapshot["board"]["components"]) == count, "saved_terminal_count": len(snapshot["board"]["terminals"]) == count * 2, "etag_empty_304": conditional_response.status_code == 304 and not conditional_response.content, "editor_snapshot_matches": len(editor_payload["canonical_document"]["components"]) == count and editor_payload["board"]["board_id"] == board_id, "context_revision_and_selection": context_revision_and_selection, "exact_membership_once": seen == expected_member_ids, "membership_pages": len(page_samples) == expected_pages, "browser_ui_exercised": False, "routing_claimed": False},
                "provider_calls": 0,
                "solver_calls": 0,
                "cleanup": {"project_retained": retain_project, "project_deleted": False, "registered_evaluation_account_retained": temporary_owner},
            }
        finally:
            if not retain_project:
                try:
                    deletion = authenticated_request(client, auth_session, "DELETE", f"/projects/{project_id}")
                    project_deleted = deletion.status_code == 204
                    if not project_deleted:
                        cleanup_errors.append(f"evaluation project deletion returned HTTP {deletion.status_code}")
                except httpx.HTTPError as error:
                    cleanup_errors.append(f"evaluation project deletion failed ({type(error).__name__})")
            if auth_session["refresh_token"]:
                try:
                    logout = client.post("/auth/logout", json={"refresh_token": auth_session["refresh_token"]})
                    if logout.status_code not in {204, 401}:
                        cleanup_errors.append(f"temporary evaluation session revocation returned HTTP {logout.status_code}")
                except httpx.HTTPError as error:
                    cleanup_errors.append(f"temporary evaluation session revocation failed ({type(error).__name__})")
            if memory_sampler:
                try:
                    memory_metrics = memory_sampler.stop()
                except (OSError, subprocess.SubprocessError) as error:
                    cleanup_errors.append(f"Docker memory sampling cleanup failed ({type(error).__name__})")

        report["cleanup"]["project_deleted"] = project_deleted
        if memory_metrics:
            report["measurements"]["api_container_memory"] = memory_metrics
            if memory_container and memory_metrics["sample_count"] == 0:
                cleanup_errors.append("Docker memory sampler produced no valid samples")
        if not retain_project and not project_deleted:
            raise RuntimeError("The temporary evaluation project could not be deleted")
        if cleanup_errors:
            raise RuntimeError("Evaluation cleanup failed: " + "; ".join(cleanup_errors))
        validate_saved_board_load_report(report)
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--components", type=int, default=None)
    parser.add_argument("--topology", choices=("local_islands", "shared_return"), default="shared_return")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--retain-project", action="store_true", help="Keep the project for browser inspection; requires a bearer from the same signed-in browser account")
    parser.add_argument("--memory-container", default=None, help="Sample Docker API container memory while requests run")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.api, args.manifest, components=args.components, topology=args.topology, seed=args.seed, timeout=args.timeout, retain_project=args.retain_project, memory_container=args.memory_container)
    output = args.output if args.output.is_absolute() else ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
    print(json.dumps({"output": output.relative_to(ROOT).as_posix(), "scope": report["scope"], "measurements": {key: value for key, value in report["measurements"].items()}, "cleanup": report["cleanup"]}, indent=2))


if __name__ == "__main__":
    main()
