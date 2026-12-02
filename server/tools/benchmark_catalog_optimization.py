"""Matched deterministic comparison of A07 single-case and A10 multi-case tools.

This benchmarks algorithm behavior on explicitly synthetic reviewed records. It
does not call an inference provider, solver, database, or external catalog.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import math
from pathlib import Path
import platform
import statistics
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = ROOT / "docs/assistant/evaluations/catalog-optimization-v1.manifest.json"
sys.path.insert(0, str(ROOT / "server/tests"))
from test_catalog_optimization import PROJECT, compare_v1, product, request_for, run


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def file_hashes() -> dict[str, str]:
    paths = [
        Path(__file__).resolve(),
        MANIFEST_PATH,
        ROOT / "server/src/server/assistant/catalog_compare.py",
        ROOT / "server/src/server/assistant/catalog_optimization.py",
        ROOT / "server/tests/test_catalog_optimization.py",
    ]
    return {path.relative_to(ROOT).as_posix(): sha256(path) for path in paths}


def nearest_rank(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percentile * len(ordered)) - 1)]


def build_records(task: dict, task_index: int):
    saved = []
    for candidate_index, value in enumerate(task["candidates"]):
        item = product(
            value["cost_case_1"], value["area_case_1"],
            value["cost_case_2"], value["area_case_2"],
            missing_case_2_area=value.get("missing_case_2_area", False),
            voltage_1=value["voltage_case_1"], voltage_2=value["voltage_case_2"],
        )
        base = 1_000_000 + task_index * 100 + candidate_index * 10
        saved.append(item.model_copy(update={
            "part_id": uuid.UUID(int=base + 1),
            "revision_id": uuid.UUID(int=base + 2),
            "project_id": PROJECT,
        }))
    return saved


def measure(operation, repeats: int) -> dict:
    operation()  # untimed warm-up
    samples = []
    for _ in range(repeats):
        started = time.perf_counter_ns()
        operation()
        samples.append((time.perf_counter_ns() - started) / 1_000_000)
    return {
        "samples_ms": [round(value, 6) for value in samples],
        "median_ms": round(statistics.median(samples), 6),
        "p95_ms": round(nearest_rank(samples, 0.95), 6),
    }


def evaluate(manifest: dict, repeats: int) -> dict:
    task_results = []
    baseline_exact = optimizer_exact = 0
    baseline_infeasible_members = optimizer_infeasible_members = 0
    for task_index, task in enumerate(manifest["tasks"]):
        saved = build_records(task, task_index)
        request = request_for(saved)
        v1 = compare_v1(saved, request)
        v2 = run(saved, request)
        expected_status = task["expected_status"]
        expected_frontier = task["expected_robust_frontier"]
        expected_set = None if expected_frontier is None else set(expected_frontier)
        v1_frontier = v1.preferred_frontier
        v2_frontier = v2.robust_source_frontier
        v1_matches = (
            expected_status == "complete"
            and expected_set is not None
            and v1_frontier is not None
            and set(v1_frontier) == expected_set
        )
        v2_matches = v2.status == expected_status and (
            None if v2_frontier is None else set(v2_frontier)
        ) == expected_set
        baseline_exact += int(v1_matches)
        optimizer_exact += int(v2_matches)

        v1_infeasible = [
            index for index in (v1_frontier or [])
            if any(
                scenario.evaluations[index].constraint_status != "passes"
                or any(cell.status != "matched" for cell in scenario.evaluations[index].objective_cells)
                for scenario in v2.scenarios
            )
        ]
        v2_infeasible = [
            index for index in (v2_frontier or [])
            if any(
                scenario.evaluations[index].constraint_status != "passes"
                or any(cell.status != "matched" for cell in scenario.evaluations[index].objective_cells)
                for scenario in v2.scenarios
            )
        ]
        baseline_infeasible_members += len(v1_infeasible)
        optimizer_infeasible_members += len(v2_infeasible)
        assert not v2_infeasible, (task["task_id"], v2_infeasible)

        task_results.append({
            "task_id": task["task_id"],
            "expected": {"status": expected_status, "robust_frontier": expected_frontier},
            "v1": {
                "scope": "first_case_only",
                "frontier_status": v1.frontier_status,
                "frontier": v1_frontier,
                "exact_task_match": v1_matches,
                "members_infeasible_or_unknown_in_any_requested_case": v1_infeasible,
            },
            "v2": {
                "status": v2.status,
                "per_case_frontiers": [item.source_frontier for item in v2.scenarios],
                "per_case_statuses": [item.frontier_status for item in v2.scenarios],
                "robust_frontier": v2_frontier,
                "exact_task_match": v2_matches,
                "members_infeasible_or_unknown_in_any_requested_case": v2_infeasible,
            },
            "v1_latency": measure(lambda: compare_v1(saved, request), repeats),
            "v2_latency": measure(lambda: run(saved, request), repeats),
        })

    task_count = len(task_results)
    assert optimizer_exact == task_count, "A10 failed a frozen expected outcome"
    assert optimizer_infeasible_members == 0, "A10 frontier contains a failing or unknown source candidate"
    assert optimizer_exact > baseline_exact, "A10 did not improve exact task outcomes over the frozen A07 baseline"
    return {
        "schema": "catalog_optimization_v1_benchmark_result/1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "interpretation": "Deterministic algorithm-only comparison on synthetic source-record fixtures. It does not measure model answers, engineering quality, publisher evidence, solver performance, or production request latency.",
        "manifest_sha256": sha256(MANIFEST_PATH),
        "source_sha256": file_hashes(),
        "runtime": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "pydantic": importlib.metadata.version("pydantic"),
            "repeats_per_method_and_task": repeats,
        },
        "metrics": {
            "task_count": task_count,
            "v1_exact_task_matches": baseline_exact,
            "v2_exact_task_matches": optimizer_exact,
            "v1_exact_task_accuracy": baseline_exact / task_count,
            "v2_exact_task_accuracy": optimizer_exact / task_count,
            "v1_frontier_members_that_fail_or_have_unknown_evidence_in_another_case": baseline_infeasible_members,
            "v2_robust_frontier_members_that_fail_or_have_unknown_evidence": optimizer_infeasible_members,
            "provider_calls": 0,
            "provider_cost_usd": None,
            "solver_calls": 0,
            "solver_cpu_ms": None,
            "unsupported_generated_claim_rate": None,
            "not_measured_reason": "No language model answer or solver call was part of this deterministic benchmark.",
        },
        "tasks": task_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=20)
    args = parser.parse_args()
    if not 3 <= args.repeats <= 1000:
        parser.error("--repeats must be between 3 and 1000")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if manifest.get("schema") != "catalog_optimization_v1_benchmark_manifest/1" or len(manifest.get("tasks", [])) < 3:
        raise ValueError("Benchmark manifest is not the expected frozen A10 dataset")
    report = evaluate(manifest, args.repeats)
    output = args.output if args.output.is_absolute() else ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
    print(json.dumps({
        "output": output.relative_to(ROOT).as_posix(),
        "manifest_sha256": report["manifest_sha256"],
        "metrics": report["metrics"],
    }, indent=2))


if __name__ == "__main__":
    main()
