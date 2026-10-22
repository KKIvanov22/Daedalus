from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
import uuid

from fastapi import HTTPException
from pydantic import ValidationError

from server.assistant.analysis_tools import AnalysisStatusArgs, AnalysisTools, AnalysisWindowArgs, RunSpiceArgs
from server.assistant.context import BoardProjection
from server.assistant.dcp import ToolResult
from server.assistant.orchestrator import Orchestrator, TurnBudget, TurnError
from server.assistant.providers import ToolCall
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.assistant.scenarios import ScenarioCatalog
from test_assistant_context import fixture
from test_assistant_orchestrator import ScriptedAdapter


class AnalysisToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.projection = BoardProjection(fixture())
        self.scope = {key: uuid.uuid4() for key in ("board_id", "revision_id", "user_id", "message_id")}
        self.tools = AnalysisTools(session_factory=MagicMock(), revision=1, **self.scope)

    async def test_wait_releases_connections_and_rechecks_turn_cancellation(self):
        self.tools._read = Mock(side_effect=[{"job_id": "owned", "status": "pending"}, {"job_id": "owned", "status": "completed", "summary": {"actual": True}}])
        checks = []
        async def check():
            checks.append(True)
        result = await self.tools.execute("get_analysis", AnalysisStatusArgs(job_id=uuid.uuid4(), wait_seconds=1), call_id="c", check=check)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["summary"], {"actual": True})
        self.assertEqual(self.tools._read.call_count, 2)
        self.assertGreaterEqual(len(checks), 3)

        async def cancelled():
            raise TurnError("cancelled")
        with self.assertRaises(TurnError):
            await self.tools.execute("get_analysis", AnalysisStatusArgs(job_id=uuid.uuid4()), call_id="c", check=cancelled)
        self.assertEqual(self.tools._read.call_count, 2)

    async def test_incomplete_and_failed_jobs_never_become_successful_simulation_evidence(self):
        async def check():
            pass
        for state, expected in (("pending", "queued"), ("running", "queued"), ("failed", "failed"), ("cancelled", "failed")):
            self.tools._read = Mock(return_value={"job_id": "owned", "status": state})
            result = await self.tools.execute("get_analysis", AnalysisStatusArgs(job_id=uuid.uuid4()), call_id="c", check=check)
            self.assertEqual(result.status, expected)
        self.tools._read = Mock(side_effect=HTTPException(404, "Analysis not found for this pinned revision"))
        result = await self.tools.execute("get_analysis", AnalysisStatusArgs(job_id=uuid.uuid4()), call_id="c", check=check)
        self.assertEqual(result.status, "invalid_request")
        self.assertEqual(result.evidence, [])

    def test_submission_binds_identity_and_idempotency_to_server_turn(self):
        db = self.tools.session_factory.return_value.__enter__.return_value
        job = SimpleNamespace(status="pending", job_id=uuid.uuid4())
        self.tools._payload = Mock(return_value={"status": "pending", "job_id": str(job.job_id)})
        args = RunSpiceArgs(scenario_id=uuid.uuid4(), run={"analysis": {"kind": "op"}})
        with patch("server.assistant.analysis_tools.AnalysisStore") as store:
            store.return_value.create.return_value = job
            self.tools._read("run_spice", args, "call-42")
            positional, keywords = store.return_value.create.call_args
            self.assertEqual(positional[:2], (self.scope["board_id"], self.scope["user_id"]))
            self.assertEqual(positional[2].client_request_id, uuid.uuid5(self.scope["message_id"], "call-42"))
            self.assertEqual(keywords, {"message_id": self.scope["message_id"]})
            store.assert_called_once_with(db, self.tools.config)
        with self.assertRaises(ValidationError):
            RunSpiceArgs.model_validate({**args.model_dump(), "user_id": str(uuid.uuid4())})

    def test_owned_job_must_match_pinned_revision_and_waveform_budget_is_smaller_than_download(self):
        with patch("server.assistant.analysis_tools.AnalysisStore") as store:
            store.return_value.owned.return_value = SimpleNamespace(board_revision_id=uuid.uuid4())
            with self.assertRaises(HTTPException) as error:
                self.tools._owned(Mock(), uuid.uuid4())
            self.assertEqual(error.exception.status_code, 404)
        with self.assertRaises(ValidationError):
            AnalysisWindowArgs(job_id=uuid.uuid4(), signal_id="s", start=0, stop=1, max_points=501)

    def test_scenario_discovery_never_loads_model_arrays(self):
        key = str(uuid.uuid4())
        summary = {"scenario_id": key, "name": "Large models", "has_spice": True, "spice_model_count": 2000}
        load = Mock()
        catalog = ScenarioCatalog({key: summary}, load)
        tools = ReadTools(self.projection, CursorCodec("secret"), catalog)
        result = tools.execute(ReadRequest(tool="get_scenarios", expected_rev=1))
        self.assertEqual(result.data["scenarios"], [summary])
        self.assertEqual(load.call_count, 0)
        self.assertIsNone(catalog.get("foreign"))
        catalog.get(key)
        load.assert_called_once_with(key)

    async def test_submission_budget_prevents_an_extra_job_and_pending_claim_is_rejected(self):
        calls = [[ToolCall("select", "select_toolset", {"toolset": "simulation"})],
                 [ToolCall("a", "run_spice", {"scenario_id": str(uuid.uuid4()), "run": {"analysis": {"kind": "op"}}})],
                 [ToolCall("navigate", "select_toolset", {"toolset": "navigation"})],
                 [ToolCall("return", "select_toolset", {"toolset": "simulation"})],
                 [ToolCall("b", "run_spice", {"scenario_id": str(uuid.uuid4()), "run": {"analysis": {"kind": "op"}}})]]
        bridge = SimpleNamespace(execute=Mock())
        outputs = []
        async def execute(tool, args, *, call_id, check):
            outputs.append(call_id)
            return ToolResult(call_id=call_id, tool=tool, board_id=self.projection.board_id, rev=1, status="queued", data={"job_id": "owned", "status": "pending"}, evidence=[], warnings=[])
        bridge.execute = execute
        async def noop(*args, **kwargs):
            pass
        agent = Orchestrator(self.projection, ScriptedAdapter(calls), CursorCodec("secret"), replace(TurnBudget(), max_analysis_jobs=1), analyses=bridge)
        with self.assertRaises(TurnError) as error:
            await agent.run(request_id="r", session_id="s", text="solve", selected=[], viewport_um=None, history=[], check=noop, record=noop, progress=noop)
        self.assertEqual(error.exception.code, "analysis_job_budget_exceeded")
        self.assertEqual(outputs, ["a"])
        from server.assistant.dcp import AssistantResponse
        response = AssistantResponse(board_id=self.projection.board_id, rev=1, answer_markdown="Solved", certainty="confirmed", evidence_ids=["a"], highlights=[], actions=[], limitations=[], proposal_id=None)
        with self.assertRaises(TurnError) as error:
            agent.validate_response(response, {"a": {"status": "queued", "data": {}}})
        self.assertEqual(error.exception.code, "response_pending_evidence")
