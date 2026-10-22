"""Private bounded native solver output; never a successful simulation result."""
from __future__ import annotations

from pathlib import Path
import hashlib
import re
from typing import Annotated, Literal
import uuid

from pydantic import Field, StrictInt, model_validator

from .dcp import DcpModel

LOG_BYTES = 16384
STREAM_BYTES = 8192
BINDING_LIMIT = 50
Sha256 = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


class DiagnosticBinding(DcpModel):
    symbol: Annotated[str, Field(min_length=1, max_length=32)]
    entity_type: Literal["net", "component"]
    id: uuid.UUID


class SolverDiagnostic(DcpModel):
    schema_version: Literal["solver-diagnostic/1"] = "solver-diagnostic/1"
    log_tail: Annotated[str, Field(max_length=LOG_BYTES, description="At most 16384 UTF-8 bytes; server additionally enforces bytes, not just character count.")]
    log_available: bool
    log_truncated: bool
    original_output_bytes: Annotated[StrictInt, Field(ge=0)]
    return_code: StrictInt | None
    executable_sha256: Sha256
    engine_sha256: Sha256
    netlist_sha256: Sha256
    version_output: Annotated[str, Field(max_length=2048, description="At most 2048 UTF-8 bytes; shortening is explicit in version_truncated.")]
    version_truncated: bool
    bindings: Annotated[list[DiagnosticBinding], Field(max_length=BINDING_LIMIT)]
    bindings_omitted: Annotated[StrictInt, Field(ge=0)]

    @model_validator(mode="after")
    def bounded_text(self):
        if len(self.log_tail.encode("utf-8")) > LOG_BYTES or len(self.version_output.encode("utf-8")) > 2048:
            raise ValueError("Solver diagnostic exceeds its text byte budget")
        return self


def capture_diagnostic(path: Path, circuit, identity, return_code) -> SolverDiagnostic:
    tails, sizes, available = [], [], False
    for name in ("stdout.log", "stderr.log"):
        filename = path / name
        if filename.is_file():
            available = True
            with filename.open("rb") as stream:
                size = filename.stat().st_size
                sizes.append(size)
                stream.seek(max(0, size-STREAM_BYTES))
                tails.append(stream.read(STREAM_BYTES).decode("utf-8", errors="replace"))
        else:
            sizes.append(0)
            tails.append("")
    encoded = (tails[0]+"\n"+tails[1]).encode("utf-8")
    log = encoded[-LOG_BYTES:].decode("utf-8", errors="ignore") if any(sizes) else ""
    mentioned = {symbol.casefold() for symbol in re.findall(r"\b(?:0|n\d+|[rclvi]\d+)\b", log, flags=re.IGNORECASE)}
    candidates = [(symbol, kind, key) for kind, values in (("net", circuit.node_ids), ("component", circuit.element_ids)) for key, symbol in values.items() if symbol.casefold() in mentioned]
    candidates.sort()
    version = identity["version_output"].encode("utf-8")
    return SolverDiagnostic(log_tail=log, log_available=available,
                            log_truncated=any(size > STREAM_BYTES for size in sizes) or len(encoded) > LOG_BYTES,
                            original_output_bytes=sum(sizes), return_code=return_code,
                            executable_sha256=identity["executable_sha256"], engine_sha256=identity["engine_sha256"],
                            netlist_sha256=hashlib.sha256(circuit.text.encode("ascii")).hexdigest(),
                            version_output=version[:2048].decode("utf-8", errors="ignore"), version_truncated=len(version) > 2048,
                            bindings=[DiagnosticBinding(symbol=symbol, entity_type=kind, id=key) for symbol, kind, key in candidates[:BINDING_LIMIT]],
                            bindings_omitted=max(0, len(candidates)-BINDING_LIMIT))
