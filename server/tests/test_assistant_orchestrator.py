from dataclasses import replace
import json
import unittest
import uuid

from server.assistant.context import BoardProjection
from server.assistant.dcp import DcpModel, packet
from server.assistant.orchestrator import CATALOG_INSTRUCTIONS, ROUTER_INSTRUCTIONS, INSTRUCTIONS, Orchestrator, TurnBudget, TurnError, TOOL_MODELS, declarations, strict_schema
from server.assistant.toolsets import COMMON_TOOLS, TOOLSETS, tool_names
from server.assistant.providers import ModelTurn, ProviderError, ToolCall
from server.assistant.reads import CursorCodec
from test_assistant_context import fixture


class ScriptedAdapter:
    def __init__(self, calls, *, provider_attempts=1, billing_uncertain=False):
        self.calls = iter(calls)
        self.inputs = []
        self.provider_attempts = provider_attempts
        self.billing_uncertain = billing_uncertain

    async def complete(self, **kwargs):
        self.inputs.append(kwargs)
        return ModelTurn(tuple(next(self.calls)), {"role": "assistant", "native": []}, {"input_tokens": 100, "output_tokens": 30, "total_tokens": 130}, self.provider_attempts, self.billing_uncertain)


class OrchestratorTests(unittest.IsolatedAsyncioTestCase):
    def test_every_tool_is_discoverable_without_sending_the_full_catalog(self):
        registered = set(COMMON_TOOLS).union(*(set(names) for names in TOOLSETS.values()))
        self.assertEqual(registered, set(TOOL_MODELS))
        self.assertIn("compare_component_specs", TOOLSETS["catalog"])
        self.assertIn("optimize_component_alternatives", TOOLSETS["catalog_compare"])
        self.assertLess(len(ROUTER_INSTRUCTIONS), len(INSTRUCTIONS))
        self.assertLess(len(CATALOG_INSTRUCTIONS), len(INSTRUCTIONS))
        for name in ("get_component_specs", "search_component_catalog", "compare_component_specs"):
            self.assertIn(name, CATALOG_INSTRUCTIONS)
        self.assertIn("when each call's arguments are already known", CATALOG_INSTRUCTIONS)
        self.assertIn("Wait only when a later call's arguments depend", CATALOG_INSTRUCTIONS)
        self.assertIn("copy only call_id strings verbatim", CATALOG_INSTRUCTIONS)
        complete = len(json.dumps(declarations(), separators=(",", ":")).encode())
        for group in TOOLSETS:
            active = declarations(tool_names(group))
            self.assertEqual({row["name"] for row in active}, tool_names(group))
            self.assertLess(len(json.dumps(active, separators=(",", ":")).encode()), complete*.7)

    async def test_switch_replaces_schemas_and_preserves_actual_evidence(self):
        calls = [[ToolCall("c1", "get_board_overview", {})],
                 [ToolCall("switch", "select_toolset", {"toolset": "checks"})],
                 [ToolCall("erc", "run_erc", {"limit": 20, "cursor": None})],
                 [ToolCall("finish", "finish_answer", self.final(evidence_ids=["c1", "erc"]))]]
        (response, usage), adapter = await self.run_calls(calls)
        self.assertEqual(response.evidence_ids, ["c1", "erc"])
        self.assertIn("get_component", {row["name"] for row in adapter.inputs[0]["tools"]})
        self.assertNotIn("get_component", {row["name"] for row in adapter.inputs[2]["tools"]})
        self.assertIn("run_erc", {row["name"] for row in adapter.inputs[2]["tools"]})
        self.assertEqual(self.records[1][1]["evidence"], [])
        self.assertEqual(usage["toolset_switches"], 1)
        self.assertEqual(usage["active_toolset"], "checks")
        self.assertEqual(usage["tool_schema_bytes"], sum(len(json.dumps(row["tools"], separators=(",", ":")).encode()) for row in adapter.inputs))

    async def test_exact_target_reads_run_through_owned_discoverable_model_loop(self):
        component=self.projection._board.components[0]
        calls=[[ToolCall("switch", "select_toolset", {"toolset":"edits"})],
            [ToolCall("exact", "get_edit_target", {"collection":"components","target":str(component.id),"fields":["position","rotation_degrees"],"max_characters":4096,"cursor":None})],
            [ToolCall("finish", "finish_answer", self.final(evidence_ids=["exact"]))]]
        (response,usage),adapter=await self.run_calls(calls,owner_user_id=uuid.uuid4())
        self.assertEqual(self.records[1][1]["status"],"ok")
        data=self.records[1][1]["data"]
        self.assertEqual(json.loads(data["content_fragment"]),{"position":{"x":component.position.x,"y":component.position.y},"rotation_degrees":component.rotation_degrees})
        self.assertTrue(data["fragment_is_full_section"])
        self.assertEqual(data["authority"],"read_only")
        self.assertEqual(response.evidence_ids,["exact"])
        self.assertEqual(usage["active_toolset"],"edits")
        self.assertIn("get_edit_target",{row["name"] for row in adapter.inputs[1]["tools"]})
        self.assertFalse(any("commit" in row["name"] or "approve" in row["name"] for row in adapter.inputs[1]["tools"]))

    async def test_selection_cannot_be_cited_as_engineering_evidence(self):
        with self.assertRaises(TurnError) as error:
            await self.run_calls([[ToolCall("switch", "select_toolset", {"toolset": "checks"})], [ToolCall("finish", "finish_answer", self.final(evidence_ids=["switch"]))]])
        self.assertEqual(error.exception.code, "response_unknown_evidence")

    async def test_inventory_search_and_scoped_routing_are_available_through_normal_tool_loop(self):
        calls = [[ToolCall("inventory", "search_components", {"query": "U1", "component_kind": None, "side": None, "fitted": False, "nets": [], "limit": 5, "cursor": None})],
                 [ToolCall("switch", "select_toolset", {"toolset": "geometry"})],
                 [ToolCall("routes", "get_routing_summary", {"target": "shared", "layers": [], "area_um": None, "limit": 5, "cursor": None})],
                 [ToolCall("finish", "finish_answer", self.final(evidence_ids=["inventory", "routes"]))]]
        await self.run_calls(calls)
        self.assertEqual(self.records[0][1]["data"]["total_matches"], 0)
        self.assertEqual(self.records[2][1]["data"]["totals"]["centerline_length_mm"], 0)
        self.assertEqual(self.records[2][1]["data"]["routing_status"], "not_evaluated")

    async def test_inactive_calls_and_selection_batches_cannot_execute(self):
        for calls, code in [([ToolCall("check", "run_erc", {"cursor": None, "limit": 20})], "tool_not_active"),
                            ([ToolCall("switch", "select_toolset", {"toolset": "checks"}), ToolCall("c1", "get_board_overview", {})], "invalid_toolset_call_batch"),
                            ([ToolCall("switch", "select_toolset", {"toolset": "shell"})], "invalid_tool_arguments")]:
            self.records.clear()
            with self.assertRaises(TurnError) as error:
                await self.run_calls([calls])
            self.assertEqual(error.exception.code, code)
            self.assertEqual(self.records, [])

    async def test_selection_counts_toward_existing_tool_budget(self):
        with self.assertRaises(TurnError) as error:
            await self.run_calls([[ToolCall("switch", "select_toolset", {"toolset": "checks"})]], replace(TurnBudget(), max_tool_calls=0))
        self.assertEqual(error.exception.code, "tool_budget_exceeded")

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

    async def run_calls(self, calls, budget=TurnBudget(), owner_user_id=None, provider_attempts=1, billing_uncertain=False):
        adapter = ScriptedAdapter(calls, provider_attempts=provider_attempts, billing_uncertain=billing_uncertain)

        async def check():
            return None

        async def record(call, output, elapsed):
            self.records.append((call, output, elapsed))

        async def progress(event_type, payload):
            return None

        result = await Orchestrator(self.projection, adapter, CursorCodec("secret"), budget, owner_user_id=owner_user_id).run(request_id="r", session_id="s", text="inspect", selected=["U1"], viewport_um=None, history=[], check=check, record=record, progress=progress)
        return result, adapter

    async def test_board_answer_is_grounded_in_executed_read(self):
        (response, usage), adapter = await self.run_calls([[ToolCall("c1", "get_board_overview", {})], [ToolCall("finish", "finish_answer", self.final())]])
        self.assertEqual(response.certainty, "confirmed")
        self.assertEqual(usage["tool_calls"], 1)
        self.assertEqual(self.records[0][1]["data"]["components"], 3)
        self.assertNotIn('"pins":', adapter.inputs[0]["conversation"][0]["content"])

    async def test_successful_provider_retry_is_reported_as_billing_uncertain(self):
        (_, usage), _ = await self.run_calls([[ToolCall("c1", "get_board_overview", {})], [ToolCall("finish", "finish_answer", self.final())]], provider_attempts=2, billing_uncertain=True)
        self.assertEqual(usage["provider_attempts"], 4)
        self.assertEqual(usage["provider_retries"], 2)
        self.assertTrue(usage["provider_billing_uncertain"])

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

    async def test_measured_usage_from_incomplete_provider_turn_is_published(self):
        class IncompleteAdapter:
            async def complete(self, **kwargs):
                raise ProviderError("provider_incomplete", usage={"input_tokens": 30, "output_tokens": 12, "reasoning_tokens": 8, "cached_input_tokens": 2, "total_tokens": 42}, attempts=3, billing_uncertain=True)

        events = []
        async def check():return None
        async def record(*args):raise AssertionError("An incomplete response cannot execute tools")
        async def progress(event_type, payload):events.append((event_type, payload))

        with self.assertRaises(ProviderError):
            await Orchestrator(self.projection, IncompleteAdapter(), CursorCodec("secret"), TurnBudget()).run(
                request_id="r", session_id="s", text="inspect", selected=[], viewport_um=None, history=[], check=check, record=record, progress=progress)

        usage = next(payload for event_type, payload in reversed(events) if event_type == "usage")
        self.assertEqual(usage["total_tokens"], 42)
        self.assertEqual(usage["input_tokens"], 30)
        self.assertEqual(usage["model_steps"], 1)
        self.assertEqual(usage["provider_attempts"], 3)
        self.assertEqual(usage["provider_retries"], 2)
        self.assertTrue(usage["provider_billing_uncertain"])
        self.assertGreater(usage["tool_schema_bytes"], 0)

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

    def test_final_response_schema_only_offers_executed_evidence_ids(self):
        finish=next(row for row in declarations(allowed_evidence_ids=["z-call","a-call","z-call"]) if row["name"]=="finish_answer")
        self.assertEqual(finish["parameters"]["properties"]["evidence_ids"]["items"]["enum"],["a-call","z-call"])
