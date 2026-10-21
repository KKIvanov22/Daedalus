from dataclasses import replace
import unittest

from server.assistant.context import BoardProjection
from server.assistant.dcp import DcpModel, packet
from server.assistant.orchestrator import Orchestrator, TurnBudget, TurnError, declarations, strict_schema
from server.assistant.providers import ModelTurn, ToolCall
from server.assistant.reads import CursorCodec
from test_assistant_context import fixture


class ScriptedAdapter:
    def __init__(self, calls):
        self.calls = iter(calls)
        self.inputs = []

    async def complete(self, **kwargs):
        self.inputs.append(kwargs)
        return ModelTurn(tuple(next(self.calls)), {"role": "assistant", "native": []}, {"input_tokens": 100, "output_tokens": 30, "total_tokens": 130})


class OrchestratorTests(unittest.IsolatedAsyncioTestCase):
    def test_schema_projection_preserves_keyword_named_tool_arguments(self):
        from typing import Literal
        class KeywordArgs(DcpModel):
            title: str
            default: int
            format: str
            const: str
            type: Literal["literal-value"]
        schema = strict_schema(KeywordArgs)
        self.assertEqual(set(schema["properties"]), {"title", "default", "format", "const", "type"})
        self.assertEqual(schema["properties"]["type"]["enum"], ["literal-value"])
        self.assertEqual(set(schema["required"]), set(schema["properties"]))

    def setUp(self):
        self.projection = BoardProjection(fixture())
        self.records = []

    def final(self, **kwargs):
        return {"schema": "dcp/1.0", "kind": "assistant_response", "board_id": self.projection.board_id, "rev": 1, "answer_markdown": "The saved board contains three components.", "certainty": "confirmed", "evidence_ids": ["c1"], "highlights": [], "actions": [], "limitations": [], "proposal_id": None, **kwargs}

    async def run_calls(self, calls, budget=TurnBudget()):
        adapter = ScriptedAdapter(calls)

        async def check():
            return None

        async def record(call, output, elapsed):
            self.records.append((call, output, elapsed))

        async def progress(event_type, payload):
            return None

        result = await Orchestrator(self.projection, adapter, CursorCodec("secret"), budget).run(request_id="r", session_id="s", text="inspect", selected=["U1"], viewport_um=None, history=[], check=check, record=record, progress=progress)
        return result, adapter

    async def test_board_answer_is_grounded_in_executed_read(self):
        (response, usage), adapter = await self.run_calls([[ToolCall("c1", "get_board_overview", {})], [ToolCall("finish", "finish_answer", self.final())]])
        self.assertEqual(response.certainty, "confirmed")
        self.assertEqual(usage["tool_calls"], 1)
        self.assertEqual(self.records[0][1]["data"]["components"], 3)
        self.assertNotIn('"pins":', adapter.inputs[0]["conversation"][0]["content"])

    async def test_invented_evidence_and_foreign_entities_rejected(self):
        for response in (self.final(evidence_ids=["invented"]), self.final(highlights=[{"entity_type": "component", "id": "foreign", "style": "warning"}]), self.final(rev=2)):
            with self.assertRaises(TurnError):
                await self.run_calls([[ToolCall("c1", "get_board_overview", {})], [ToolCall("finish", "finish_answer", response)]])

    async def test_arbitrary_execution_and_duplicate_call_ids_rejected(self):
        for calls in ([[ToolCall("c1", "execute_sql", {"query": "DELETE"})]], [[ToolCall("c1", "get_board_overview", {})], [ToolCall("c1", "get_board_overview", {})]]):
            with self.assertRaises(TurnError):
                await self.run_calls(calls)

    async def test_tool_and_token_budgets_stop_execution(self):
        with self.assertRaises(TurnError) as error:
            await self.run_calls([[ToolCall("c1", "get_board_overview", {})]], replace(TurnBudget(), max_tool_calls=0))
        self.assertEqual(error.exception.code, "tool_budget_exceeded")
        with self.assertRaises(TurnError) as error:
            await self.run_calls([[ToolCall("c1", "get_board_overview", {})]], replace(TurnBudget(), max_total_tokens=1))
        self.assertEqual(error.exception.code, "token_budget_exceeded")

    async def test_large_tool_result_is_explicitly_partial(self):
        await self.run_calls([[ToolCall("c1", "get_component", {"target": "U1"})], [ToolCall("finish", "finish_answer", self.final(certainty="insufficient_evidence", limitations=["Need narrower scope"]))]], replace(TurnBudget(), max_tool_bytes=50))
        output = self.records[-1][1]
        self.assertEqual(output["status"], "partial")
        self.assertFalse(output["data"]["complete"])

    def test_provider_tool_schemas_are_closed_and_all_properties_required(self):
        def inspect(value):
            if isinstance(value, dict):
                if value.get("type") == "object":
                    self.assertFalse(value["additionalProperties"])
                    self.assertEqual(set(value["required"]), set(value.get("properties", {})))
                self.assertNotIn("$ref", value)
                for item in value.values():
                    inspect(item)
            elif isinstance(value, list):
                for item in value:
                    inspect(item)
        for tool in declarations():
            inspect(tool["parameters"])
