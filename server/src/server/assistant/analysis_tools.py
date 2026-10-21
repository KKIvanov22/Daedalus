"""Revision-bound model tools; authority comes from the durable turn, never args."""
from __future__ import annotations

import asyncio
from typing import Annotated
import uuid

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select, tuple_

from server.models import AnalysisArtifact, AnalysisJob, PcbBoard, PcbBoardRevision, Project
from .analysis_config import AnalysisSettings
from .analysis_results import WaveformRequest, read_window
from .analysis_store import AnalysisStore, CreateAnalysisRequest, artifact_usable, job_payload
from .dcp import DcpModel, ToolResult
from .spice import SpiceRunInput


class RunSpiceArgs(DcpModel):
    scenario_id: uuid.UUID
    run: SpiceRunInput


class AnalysisStatusArgs(DcpModel):
    job_id: uuid.UUID
    wait_seconds: Annotated[int, Field(strict=True, ge=0, le=10)] = 0


class AnalysisHistoryArgs(DcpModel):
    before: uuid.UUID | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=20)] = 10


class AnalysisWindowArgs(WaveformRequest):
    job_id: uuid.UUID
    max_points: Annotated[int, Field(strict=True, ge=4, le=500)] = 100


ANALYSIS_TOOLS = {
    "run_spice": (RunSpiceArgs, "Queue a real bounded SPICE solve using an existing explicit model scenario for this revision. Never invent models or scenario IDs. Queued is not a solved result; use get_analysis to await actual results. Submissions consume the configured per-turn analysis budget."),
    "get_analysis": (AnalysisStatusArgs, "Read an owned SPICE job for this pinned board revision, with completed full-sample summary, signals and provenance. Optionally wait up to 10 seconds without holding a database connection. Pending/failed results are not simulated evidence."),
    "list_analyses": (AnalysisHistoryArgs, "Page owned analysis metadata for this exact board revision; summaries and waveform arrays are omitted. Use get_analysis for completed results."),
    "get_waveform_window": (AnalysisWindowArgs, "Read an actual completed signal over explicit axis bounds (seconds, Hz or source sweep SI units) with at most 500 extrema-preserving points. Get signal IDs and bounds from get_analysis. Statistics use full samples; sample RMS is not a time integral. AC supports magnitude/real/imaginary/phase_degrees."),
}


class AnalysisTools:
    def __init__(self, *, session_factory, board_id, revision_id, revision, user_id, message_id, wake=None, config=None):
        self.session_factory = session_factory
        self.board_id, self.revision_id, self.revision = uuid.UUID(str(board_id)), uuid.UUID(str(revision_id)), revision
        self.user_id, self.message_id = uuid.UUID(str(user_id)), uuid.UUID(str(message_id))
        self.wake = wake
        self.config = config or AnalysisSettings.from_environment()

    def _owned(self, db, job_id):
        job = AnalysisStore(db, self.config).owned(job_id, self.user_id)
        if job.board_revision_id != self.revision_id:
            # Do not disclose other board/revision details, even to the owner.
            raise HTTPException(404, "Analysis not found for this pinned revision")
        return job

    def _payload(self, db, job, *, summary=True, available=None):
        data = job_payload(job, self.revision)
        data["board_id"] = str(self.board_id)
        data["artifact_available"] = available if available is not None else bool(job.artifact_id and db.scalar(select(AnalysisArtifact.artifact_id).where(AnalysisArtifact.artifact_id == job.artifact_id, artifact_usable())))
        if not summary:
            data["signal_count"], data["summary"] = len(data["summary"].get("signals", [])), {}
        return data

    def _read(self, tool, args, call_id):
        with self.session_factory() as db:
            if tool == "run_spice":
                body = CreateAnalysisRequest(client_request_id=uuid.uuid5(self.message_id, call_id), expected_rev=self.revision, scenario_id=args.scenario_id, run=args.run)
                job = AnalysisStore(db, self.config).create(self.board_id, self.user_id, body, message_id=self.message_id)
                data = self._payload(db, job)
            elif tool == "get_analysis":
                data = self._payload(db, self._owned(db, args.job_id))
            elif tool == "get_waveform_window":
                job = self._owned(db, args.job_id)
                body = WaveformRequest.model_validate(args.model_dump(exclude={"job_id"}))
                data = read_window(db, job, body)
                data["input_provenance"] = "explicit_user_supplied_unverified_models"
            elif tool == "list_analyses":
                usable = select(AnalysisArtifact.artifact_id).where(AnalysisArtifact.artifact_id == AnalysisJob.artifact_id, artifact_usable()).exists()
                query = select(AnalysisJob, usable).where(AnalysisJob.board_revision_id == self.revision_id, AnalysisJob.owner_user_id == self.user_id)
                # Recheck ownership via the same store predicate, including the
                # empty history case. The worker's control check also fences transfers.
                allowed = db.scalar(select(PcbBoardRevision.revision_id).join(PcbBoard, PcbBoard.board_id == PcbBoardRevision.board_id).join(Project, Project.project_id == PcbBoard.project_id).where(PcbBoardRevision.revision_id == self.revision_id, PcbBoard.board_id == self.board_id, Project.owner_user_id == self.user_id))
                if allowed is None:
                    raise HTTPException(404, "Board revision not found")
                if args.before:
                    pivot = self._owned(db, args.before)
                    query = query.where(tuple_(AnalysisJob.created_at, AnalysisJob.job_id) < (pivot.created_at, pivot.job_id))
                rows = list(db.execute(query.order_by(AnalysisJob.created_at.desc(), AnalysisJob.job_id.desc()).limit(args.limit+1)))
                data = {"jobs": [self._payload(db, row, summary=False, available=bool(available)) for row, available in rows[:args.limit]], "complete": len(rows) <= args.limit,
                        "next_cursor": str(rows[args.limit-1][0].job_id) if len(rows) > args.limit else None}
            else:
                raise ValueError("Unknown analysis tool")
        # Redis only wakes workers. PostgreSQL polling still runs on failure.
        if tool == "run_spice" and data["status"] == "pending" and self.wake:
            try:
                self.wake(data["job_id"])
            except Exception:
                pass
        return data

    async def execute(self, tool, args, *, call_id, check):
        base = dict(call_id=call_id, tool=tool, board_id=str(self.board_id), rev=self.revision, evidence=[], warnings=[])
        try:
            deadline = asyncio.get_running_loop().time() + (args.wait_seconds if tool == "get_analysis" else 0)
            while True:
                await check()
                data = await asyncio.to_thread(self._read, tool, args, call_id)
                if tool != "get_analysis" or data["status"] not in {"pending", "running"} or asyncio.get_running_loop().time() >= deadline:
                    break
                await asyncio.sleep(min(.5, max(0, deadline-asyncio.get_running_loop().time())))
            await check()
        except HTTPException as error:
            # Fixed, sanitized application errors only; no storage/provider bodies.
            status = "invalid_request" if error.status_code in {404, 409, 422} else "unavailable" if error.status_code in {429, 503} else "failed"
            return ToolResult(**base, status=status, data={"http_status": error.status_code, "error": error.detail})
        state = data.get("status")
        status = "queued" if state in {"pending", "running"} else "failed" if state in {"failed", "cancelled"} else "partial" if data.get("complete") is False else "ok"
        base["evidence"] = [f"board:{self.board_id}:{self.revision}"]
        if data.get("job_id"):
            base["evidence"].append("analysis:"+data["job_id"])
        return ToolResult(**base, status=status, data=data)
