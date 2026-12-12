from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
import uuid

from fastapi import HTTPException
from pydantic import ValidationError

from server.assistant.context import BoardProjection
from server.assistant.dcp import ToolResult
from server.assistant.model_drafts import ModelDraftScope
from server.assistant.orchestrator import EDIT_INSTRUCTIONS, Orchestrator, TurnBudget, TurnError
from server.assistant.proposal_tools import GetProposalSpiceArgs, ModelDraftTools, SelectEditOperationsArgs
from server.assistant.proposal_wire import proposal_wire_contract
from server.assistant.providers import ToolCall
from server.assistant.reads import CursorCodec
from server.assistant.sessions import digest
from test_assistant_context import fixture
from test_assistant_orchestrator import ScriptedAdapter


async def noop(*args,**kwargs):pass


class ProposalToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.projection=BoardProjection(fixture());self.session_id=str(uuid.uuid4())
        self.scope=ModelDraftScope(user_id=uuid.uuid4(),board_id=self.projection.board_id,revision_id=uuid.uuid4(),revision=1,
            message_id=uuid.uuid4(),request_sha256="1"*64,model="verification/no_inference",provider_binding="2"*64)
        self.tools=ModelDraftTools(session_factory=Mock(),scope=self.scope)
        self.identifier=str(uuid.uuid4());self.records=[]
        self.intent={"rationale":"Review exact changes","expected_benefit":"Claimed benefit only","risks":["No operating analysis ran"],"operations":[
            {"type":"set_rule","payload":{"rule":"min_clearance_nm","value_nm":123457}},
            {"type":"update_component_properties","payload":{"component_id":str(self.projection._board.components[0].id),"value":"0 Ω"}}]}
        self.arguments=proposal_wire_contract(["set_rule","update_component_properties"]).encode(self.intent)
        now=datetime.now(timezone.utc)
        self.receipt={"schema":"edit_proposal_receipt/1","proposal_id":self.identifier,"client_request_id":str(uuid.uuid4()),
            "board_id":self.projection.board_id,"project_id":str(uuid.uuid4()),"base_revision_id":str(self.scope.revision_id),"base_revision":1,
            "request_sha256":"3"*64,"base_sha256":"4"*64,"preview_sha256":"5"*64,"payload_sha256":"6"*64,"payload_bytes":100,
            "operation_count":2,"change_count":2,"status":"pending_source","transaction_id":None,"transaction_kind":"edit","source_transaction_id":None,
            "created_at":now.isoformat(),"expires_at":(now+timedelta(days=1)).isoformat(),"receipt_expires_at":(now+timedelta(days=30)).isoformat(),
            "source":{"session_id":self.session_id,"message_id":str(self.scope.message_id),"call_id":"draft","arguments_sha256":digest(self.arguments),
                "request_sha256":self.scope.request_sha256,"model":self.scope.model,"provider_binding":self.scope.provider_binding,"consent_generation":1}}
        self.result=ToolResult(call_id="draft",tool="propose_edit",board_id=self.projection.board_id,rev=1,status="ok",data={"proposal":self.receipt},evidence=["immutable-preview"],warnings=[])
        self.bridge=SimpleNamespace(execute=AsyncMock(return_value=self.result))

    def finish(self,**changes):
        return {"board_id":self.projection.board_id,"rev":1,"answer_markdown":"An unapproved draft is ready for review.","certainty":"confirmed",
            "evidence_ids":["draft"],"highlights":[],"actions":[{"type":"show_proposal","proposal_id":self.identifier}],"limitations":["No operating analysis ran"],"proposal_id":self.identifier,**changes}

    def calls(self,final=None):
        return [[ToolCall("edits","select_toolset",{"toolset":"edits"})],
            [ToolCall("operations","select_edit_operations",{"operations":["update_component_properties","set_rule"]})],
            [ToolCall("draft","propose_edit",self.arguments)],
            [ToolCall("finish","finish_answer",self.finish() if final is None else final)]]

    async def run_calls(self,calls,*,budget=TurnBudget()):
        adapter=ScriptedAdapter(calls)
        async def record(call,value,elapsed):self.records.append(value)
        agent=Orchestrator(self.projection,adapter,CursorCodec("secret"),budget,drafts=self.bridge,owner_user_id=self.scope.user_id)
        result=await agent.run(request_id=str(self.scope.message_id),session_id=self.session_id,text="Prepare a draft",selected=[],viewport_um=None,history=[],check=noop,record=record,progress=noop)
        return result,adapter

    async def test_selected_mixed_contract_is_next_step_only_and_preserves_omission(self):
        (response,usage),adapter=await self.run_calls(self.calls())
        self.assertEqual(response.proposal_id,self.identifier);self.assertEqual(usage["tool_calls"],3)
        self.assertNotIn("propose_edit",{row["name"] for row in adapter.inputs[1]["tools"]})
        selected=next(row for row in adapter.inputs[2]["tools"] if row["name"]=="propose_edit")
        self.assertNotIn("finish_answer",{row["name"] for row in adapter.inputs[2]["tools"]})
        self.assertIn("finish_answer",{row["name"] for row in adapter.inputs[3]["tools"]})
        self.assertNotIn("propose_edit",{row["name"] for row in adapter.inputs[3]["tools"]})
        self.assertEqual({row["name"] for row in adapter.inputs[3]["tools"]},{"select_toolset","finish_answer","list_edit_targets","get_edit_target","select_edit_operations","get_proposal_analysis","get_proposal_spice"})
        finish=next(row for row in adapter.inputs[3]["tools"] if row["name"]=="finish_answer")["parameters"]
        self.assertEqual(finish["properties"]["highlights"]["maxItems"],0)
        actions=finish["properties"]["actions"]
        self.assertEqual((actions["minItems"],actions["maxItems"],actions["uniqueItems"]),(1,1,True))
        action=actions["items"]["properties"]
        self.assertEqual(action["type"]["enum"],["show_proposal"])
        self.assertEqual(action["proposal_id"],{"type":"string","enum":[self.identifier]})
        self.assertEqual(action["id"],{"type":"null"})
        self.assertIn({"type":"string","enum":[self.identifier]},finish["properties"]["proposal_id"]["anyOf"])
        self.assertEqual(adapter.inputs[1]["instructions"],EDIT_INSTRUCTIONS)
        variants=selected["parameters"]["properties"]["operations"]["items"]["anyOf"]
        self.assertEqual({row["properties"]["type"]["enum"][0] for row in variants},{"set_rule","update_component_properties"})
        self.assertFalse(any("commit" in row["name"] or "approve" in row["name"] or "undo" in row["name"] for row in adapter.inputs[2]["tools"]))
        call,names=self.bridge.execute.call_args.args
        self.assertEqual(proposal_wire_contract(names).decode(call.arguments).model_dump(mode="json",exclude_unset=True),self.intent)
        self.assertNotIn("properties",self.intent["operations"][1]["payload"])
        self.assertEqual(self.records[1]["evidence"],[])

    async def test_selected_operations_cannot_finish_without_a_created_draft(self):
        calls=[[ToolCall("edits","select_toolset",{"toolset":"edits"})],
            [ToolCall("operations","select_edit_operations",{"operations":["set_rule"]})],
            [ToolCall("premature","finish_answer",self.finish())]]
        adapter=ScriptedAdapter(calls)
        async def record(call,value,elapsed):self.records.append(value)
        agent=Orchestrator(self.projection,adapter,CursorCodec("secret"),TurnBudget(),drafts=self.bridge,owner_user_id=self.scope.user_id)
        with self.assertRaises(TurnError) as error:
            await agent.run(request_id=str(self.scope.message_id),session_id=self.session_id,text="Prepare a draft",selected=[],viewport_um=None,
                history=[],check=noop,record=record,progress=noop)
        self.assertEqual(error.exception.code,"tool_not_active")
        available={row["name"] for row in adapter.inputs[2]["tools"]}
        self.assertEqual(available,{"get_edit_target","select_edit_operations","propose_edit"})

    async def test_second_draft_requires_a_fresh_selection_and_proposal(self):
        calls=[*self.calls()[:3],[ToolCall("operations-again","select_edit_operations",{"operations":["set_rule"]})],
            [ToolCall("premature-again","finish_answer",self.finish())]]
        adapter=ScriptedAdapter(calls)
        async def record(call,value,elapsed):self.records.append(value)
        agent=Orchestrator(self.projection,adapter,CursorCodec("secret"),TurnBudget(),drafts=self.bridge,owner_user_id=self.scope.user_id)
        with self.assertRaises(TurnError) as error:
            await agent.run(request_id=str(self.scope.message_id),session_id=self.session_id,text="Prepare a draft",selected=[],viewport_um=None,
                history=[],check=noop,record=record,progress=noop)
        self.assertEqual(error.exception.code,"tool_not_active")
        available={row["name"] for row in adapter.inputs[4]["tools"]}
        self.assertEqual(available,{"get_edit_target","select_edit_operations","propose_edit"})
        self.bridge.execute.assert_awaited_once()

    async def test_selection_is_not_citable_and_proposals_need_their_actual_cited_call(self):
        for changes in [{"evidence_ids":["operations"]},{"proposal_id":str(uuid.uuid4())},
            {"actions":[{"type":"show_proposal","proposal_id":str(uuid.uuid4())}]},
            {"evidence_ids":[],"certainty":"insufficient_evidence"}]:
            with self.subTest(changes=changes),self.assertRaises(TurnError):await self.run_calls(self.calls(self.finish(**changes)))

    async def test_actual_scoped_analysis_read_is_recorded_and_citable_after_draft_creation(self):
        read=ToolResult(call_id="calculation",tool="get_proposal_analysis",board_id=self.projection.board_id,rev=1,status="partial",
            data={"proposal_id":self.identifier,"analysis_complete":False,"page_complete":True,"results":[]},evidence=["saved-calculation"],warnings=[])
        self.bridge.analysis=AsyncMock(return_value=read)
        calls=self.calls(self.finish(evidence_ids=["draft","calculation"]))
        calls.insert(-1,[ToolCall("calculation","get_proposal_analysis",{"proposal_id":self.identifier,"analysis_index":0,"phase":"proposed","limit":1})])
        (response,_),adapter=await self.run_calls(calls)
        self.assertEqual(response.evidence_ids,["draft","calculation"])
        args=self.bridge.analysis.call_args.args[0]
        self.assertEqual(str(args.proposal_id),self.identifier)
        self.assertEqual(args.phase,"proposed")
        self.assertEqual(self.bridge.analysis.call_args.kwargs["call_id"],"calculation")
        self.assertTrue(any(row["tool"]=="get_proposal_analysis" and row["status"]=="partial" for row in self.records))
        self.assertIn("get_proposal_analysis",{item["name"] for item in adapter.inputs[3]["tools"]})

    async def test_actual_proposal_spice_read_is_scoped_recorded_and_citable(self):
        read=ToolResult(call_id="spice",tool="get_proposal_spice",board_id=self.projection.board_id,rev=1,status="partial",
            data={"schema":"proposal_spice_read/1","proposal_id":self.identifier,"phase":"proposed","page_complete":False},evidence=["proposal-spice"],warnings=[])
        self.bridge.spice=AsyncMock(return_value=read)
        calls=self.calls(self.finish(evidence_ids=["draft","spice"]))
        calls.insert(-1,[ToolCall("spice","get_proposal_spice",{"proposal_id":self.identifier,"pair_id":str(uuid.uuid4()),"phase":"proposed","limit":2})])
        (response,_),adapter=await self.run_calls(calls)
        self.assertEqual(response.evidence_ids,["draft","spice"])
        args=self.bridge.spice.call_args.args[0]
        self.assertIsInstance(args,GetProposalSpiceArgs)
        self.assertEqual(args.phase,"proposed")
        self.assertEqual(self.bridge.spice.call_args.kwargs["call_id"],"spice")
        self.assertTrue(any(row["tool"]=="get_proposal_spice" and row["status"]=="partial" for row in self.records))
        self.assertIn("get_proposal_spice",{item["name"] for item in adapter.inputs[3]["tools"]})

    async def test_scope_or_failed_receipts_cannot_be_referenced(self):
        self.receipt["source"]["message_id"]=str(uuid.uuid4())
        with self.assertRaises(TurnError) as error:await self.run_calls(self.calls())
        self.assertEqual(error.exception.code,"proposal_scope_mismatch")
        self.assertFalse(any(row["tool"]=="propose_edit" for row in self.records))
        self.receipt["source"]["message_id"]=str(self.scope.message_id)
        self.result.status="invalid_request";self.result.data={"error":"No draft"}
        with self.assertRaises(TurnError):await self.run_calls(self.calls())

    async def test_prior_proposal_remains_citable_after_switching_away_and_back(self):
        calls=self.calls()
        (response,_),adapter=await self.run_calls([*calls[:3],
            [ToolCall("navigate","select_toolset",{"toolset":"navigation"})],
            [ToolCall("return","select_toolset",{"toolset":"edits"})],calls[-1]])
        self.assertEqual(response.proposal_id,self.identifier)
        self.assertNotIn("propose_edit",{row["name"] for row in adapter.inputs[4]["tools"]})
        self.assertNotIn("propose_edit",{row["name"] for row in adapter.inputs[5]["tools"]})
        self.assertNotIn("propose_edit",self.records[-1]["data"]["tools"])

    def test_generated_selection_schema_is_closed_and_matches_the_runtime_registry(self):
        saved=json.loads((Path(__file__).resolve().parents[2]/"docs/assistant/edit_operation_selection.schema.json").read_text())
        self.assertEqual(saved,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://daedalus.local/schemas/edit_operation_selection/1",**SelectEditOperationsArgs.model_json_schema()})
        self.assertFalse(saved["additionalProperties"])
        with self.assertRaises(ValidationError):SelectEditOperationsArgs(operations=["set_rule"],user_id=str(uuid.uuid4()))

    async def test_operation_selection_batches_and_undeclared_commands_are_rejected(self):
        prefix=self.calls()[:1]
        for calls,code in [([ToolCall("draft","propose_edit",self.arguments)],"tool_not_allowed"),
            ([ToolCall("select","select_edit_operations",{"operations":["set_rule"]}),ToolCall("draft","propose_edit",self.arguments)],"invalid_operation_selection_batch"),
            ([ToolCall("select","select_edit_operations",{"operations":["set_rule","set_rule"]})],"invalid_tool_arguments")]:
            with self.subTest(code=code),self.assertRaises(TurnError) as error:await self.run_calls([*prefix,calls])
            self.assertEqual(error.exception.code,code)
        self.bridge.execute.assert_not_awaited()
        for values in [["execute_sql"],[],["set_rule"]*30]:
            with self.assertRaises(ValidationError):SelectEditOperationsArgs(operations=values)

    async def test_malformed_provider_call_identities_fail_before_any_trace_or_draft(self):
        for identity in [None,[],True," ","x"*256,"control\ncall","bad\ud800call"]:
            self.records.clear()
            with self.subTest(identity=repr(identity)),self.assertRaises(TurnError) as error:
                await self.run_calls([[ToolCall(identity,"select_toolset",{"toolset":"edits"})]])
            self.assertEqual(error.exception.code,"invalid_tool_call");self.assertEqual(self.records,[])
        self.bridge.execute.assert_not_awaited()

    async def test_existing_budgets_fence_drafts_and_never_rewrite_an_atomic_receipt(self):
        with self.assertRaises(TurnError) as error:await self.run_calls(self.calls(),budget=replace(TurnBudget(),max_tool_calls=2))
        self.assertEqual(error.exception.code,"tool_budget_exceeded");self.bridge.execute.assert_not_awaited()
        # Selections fit; the exact receipt does not. Its atomic trace must not
        # be replaced with a partial record during the second delivery path.
        self.records.clear()
        with self.assertRaises(TurnError) as error:await self.run_calls(self.calls(),budget=replace(TurnBudget(),max_tool_bytes=450))
        self.assertEqual(error.exception.code,"tool_result_budget_exceeded")
        self.assertFalse(any(row["tool"]=="propose_edit" for row in self.records))
        self.assertEqual(self.result.status,"ok")

    async def test_canonical_rejections_are_not_success_and_unexpected_details_stay_private(self):
        for status,expected in [(422,"invalid_request"),(410,"invalid_request"),(429,"unavailable"),(500,"failed")]:
            self.tools._create=Mock(side_effect=HTTPException(status,"private sentinel"))
            result=await self.tools.execute(ToolCall("draft","propose_edit",self.arguments),["set_rule","update_component_properties"],check=noop)
            self.assertEqual(result.status,expected);self.assertEqual(result.evidence,[])
            if status==500:self.assertNotIn("private sentinel",json.dumps(result.data))
        self.tools._create=Mock(return_value=self.result)
        async def cancelled():raise TurnError("cancelled")
        with self.assertRaises(TurnError):await self.tools.execute(ToolCall("draft","propose_edit",self.arguments),["set_rule"],check=cancelled)
        self.tools._create.assert_not_called()
