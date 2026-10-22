"""Bounded Linux ngspice execution, with cancellable child-process cleanup."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Annotated

from pydantic import Field

from .dcp import DcpModel
from .spice import GeneratedCircuit, SpiceRunInput
from .spice_raw import SpiceArtifact, parse_raw
from .solver_diagnostics import SolverDiagnostic, capture_diagnostic


class SolverLimits(DcpModel):
    wall_seconds: Annotated[int, Field(strict=True, ge=1, le=120)] = 30
    cpu_seconds: Annotated[int, Field(strict=True, ge=1, le=120)] = 20
    memory_bytes: Annotated[int, Field(strict=True, ge=64*1024*1024, le=2*1024**3)] = 512*1024*1024
    file_bytes: Annotated[int, Field(strict=True, ge=1024, le=128*1024*1024)] = 16*1024*1024


class SolverError(RuntimeError):
    def __init__(self, code: str, *, log_tail="", diagnostic: SolverDiagnostic | None = None):
        super().__init__(code)
        self.code = code
        self.log_tail = log_tail
        self.diagnostic = diagnostic


@dataclass(frozen=True)
class SolverOutcome:
    artifact: SpiceArtifact
    provenance: dict
    warnings: tuple[str, ...]
    log_tail: str


@lru_cache(maxsize=1)
def solver_identity():
    if sys.platform != "linux":
        raise SolverError("solver_requires_linux_worker")
    binary = shutil.which("ngspice", path=os.defpath)
    if binary is None:
        raise SolverError("solver_not_installed")
    result = subprocess.run([binary, "--version"], capture_output=True, timeout=5, env={"PATH": os.defpath, "LANG": "C"})
    if result.returncode or len(result.stdout) > 16384:
        raise SolverError("solver_identity_unavailable")
    source = hashlib.sha256()
    for name in ("spice.py", "spice_raw.py", "spice_runner.py", "solver_diagnostics.py", "analysis_artifacts.py", "waveforms.py"):
        source.update(name.encode())
        source.update(Path(__file__).with_name(name).read_bytes())
    return {"executable_sha256": hashlib.sha256(Path(binary).read_bytes()).hexdigest(), "engine_sha256": source.hexdigest(), "version_output": result.stdout.decode("ascii", errors="replace").strip()}


def _tail(path: Path, limit=8192):
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size-limit))
        return stream.read(limit).decode("utf-8", errors="replace")


async def _stop(process):
    if process.returncode is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), 1)
    except TimeoutError:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.wait()


async def solve_generated(circuit: GeneratedCircuit, request: SpiceRunInput, *, limits: SolverLimits | None = None, check=None) -> SolverOutcome:
    limits = limits or SolverLimits()
    captured = {}
    try:
        async with asyncio.timeout(limits.wall_seconds):
            return await _solve_generated(circuit, request, limits=limits, check=check, captured=captured)
    except TimeoutError as error:
        raise SolverError("solver_wall_budget_exceeded", diagnostic=captured.get("diagnostic")) from error
    except SolverError as error:
        if error.diagnostic is None:
            error.diagnostic = captured.get("diagnostic")
        raise


async def _solve_generated(circuit: GeneratedCircuit, request: SpiceRunInput, *, limits: SolverLimits, check=None, captured) -> SolverOutcome:
    limits = limits or SolverLimits()
    identity = solver_identity()
    encoded = circuit.text.encode("ascii")
    if len(encoded) > 2*1024*1024:
        raise SolverError("solver_netlist_budget_exceeded")
    started = time.monotonic()
    with TemporaryDirectory(prefix="daedalus-spice-") as directory:
        path = Path(directory)
        path.joinpath("input.cir").write_bytes(encoded)
        process = None
        completed = False
        try:
            with path.joinpath("stdout.log").open("wb") as stdout, path.joinpath("stderr.log").open("wb") as stderr:
                if check:
                    await check()
                process = await asyncio.create_subprocess_exec(sys.executable, "-m", "server.assistant.spice_exec",
                    "--cpu-seconds", str(limits.cpu_seconds), "--memory-bytes", str(limits.memory_bytes), "--file-bytes", str(limits.file_bytes),
                    cwd=directory, env={"PATH": os.defpath, "LANG": "C", "PYTHONDONTWRITEBYTECODE": "1"},
                    stdout=stdout, stderr=stderr, start_new_session=True)
                waiting = asyncio.create_task(process.wait())
                try:
                    while not waiting.done():
                        await asyncio.wait({waiting}, timeout=.2)
                        if check:
                            await check()
                finally:
                    await _stop(process)
                    await waiting
            log = _tail(path/"stdout.log")+"\n"+_tail(path/"stderr.log")
            raw_path = path/"result.raw"
            if any(item.is_file() and item.stat().st_size >= limits.file_bytes for item in (raw_path, path/"stdout.log", path/"stderr.log")):
                raise SolverError("solver_output_budget_exceeded", log_tail=log)
            if process.returncode == -signal.SIGXCPU:
                raise SolverError("solver_cpu_budget_exceeded", log_tail=log)
            if process.returncode == -signal.SIGKILL:
                raise SolverError("solver_resource_limit", log_tail=log)
            if process.returncode or not raw_path.is_file():
                raise SolverError("solver_failed", log_tail=log)
            try:
                artifact = parse_raw(raw_path.read_bytes(), circuit, request, max_bytes=limits.file_bytes)
            except ValueError as error:
                raise SolverError("solver_invalid_output", log_tail=log) from error
            warnings = list(circuit.warnings)
            if any(marker in log.lower() for marker in ("warning", "singular matrix", "gmin stepping", "source stepping")):
                warnings.append("Solver reported warnings or convergence assistance; inspect the retained solver log before interpreting results.")
            completed = True
            return SolverOutcome(artifact, {**identity, "netlist_sha256": hashlib.sha256(encoded).hexdigest(), "wall_seconds": round(time.monotonic()-started, 6), "limits": limits.model_dump()}, tuple(warnings), log)
        finally:
            if process is not None:
                await _stop(process)
            # Read only after child cleanup and before private temp files vanish.
            # Diagnostic capture must never replace the real solver failure.
            if not completed:
                try:
                    captured["diagnostic"] = capture_diagnostic(path, circuit, identity, process.returncode if process is not None else None)
                except (OSError, ValueError):
                    pass
