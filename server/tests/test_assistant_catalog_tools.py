from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
import uuid

from fastapi import HTTPException
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from server.assistant.catalog_tools import CatalogDetailArgs, CatalogDetailResult, CatalogLookupArgs, CatalogSearchArgs, CatalogTools, section_value
from server.assistant.catalog_lookup import LookupRecord, SpecLookupResult, project_fields
from server.assistant.catalog_review_check import ReviewHead
from server.assistant.context import BoardProjection
from server.assistant.dcp import ToolResult, packet
from server.assistant.orchestrator import Orchestrator, TurnBudget, TurnError
from server.assistant.providers import ToolCall
from test_assistant_context import fixture
from test_assistant_orchestrator import ScriptedAdapter
from test_catalog_lookup import record
from test_spec_contracts import content


def saved_store(saved):
    raw=saved.model_dump_json(by_alias=True).encode()
    sha=hashlib.sha256(raw).hexdigest()
    head=ReviewHead(part_id=saved.part_id,revision_id=saved.revision_id,sha256=sha,version=saved.version,state=saved.state,identity=saved.identity)
    reference=LookupRecord(part_id=saved.part_id,revision_id=saved.revision_id,sha256=sha,record_bytes=len(raw),version=saved.version,state=saved.state,identity=saved.identity,previous_revision_id=None,previous_sha256=None)
    store=Mock()
    store.documents.board_project.return_value=SimpleNamespace(project_id=saved.project_id)
    store.owned.return_value=SimpleNamespace(project_id=saved.project_id)
    store.record.return_value=(raw,saved,{"revision":{"record_sha256":sha,"record_bytes":len(raw)},"part":{"head_revision_id":head.revision_id,"head_sha256":sha,"version":head.version,"state":head.state,"identity":head.identity.model_dump()},"is_current":True})
    attrs,fields,missing,provenance=project_fields(saved,[])
    lookup=SpecLookupResult(project_id=saved.project_id,selector={"kind":"part","part_id":saved.part_id},status="matched" if saved.review else "withdrawn",candidate_count=1,record=reference,current_head=head,is_current=True,selection="current_head",attributes=attrs,fields=fields,declared_missing=missing,provenance=provenance)
    return store,lookup


class CatalogToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.projection=BoardProjection(fixture())
        self.scope={"board_id":self.projection.board_id,"revision_id":uuid.uuid4(),"user_id":uuid.uuid4(),"revision":self.projection.rev}
        self.bridge=CatalogTools(session_factory=MagicMock(),secret="explicit-test-secret",max_bytes=32000,**self.scope)
        self.db=self.bridge.session_factory.return_value.__enter__.return_value
        self.db.scalar.return_value=self.projection.rev

    async def test_scope_rejects_foreign_and_stale_boards_before_catalog_access(self):
        args=CatalogLookupArgs(selector={"kind":"mpn","mpn":"QA"})
        async def check(): pass
        for current in [None,self.projection.rev+1]:
            self.db.scalar.return_value=current
            with patch("server.assistant.catalog_tools.lookup_specs") as lookup:
                result=await self.bridge.execute("get_component_specs",args,call_id="c",check=check)
            self.assertEqual(result.status,"invalid_request")
            self.assertEqual(result.evidence,[]);lookup.assert_not_called()

    async def test_board_change_after_read_and_turn_cancellation_discard_data(self):
        saved=record();_store,lookup=saved_store(saved)
        args=CatalogLookupArgs(selector={"kind":"mpn","mpn":"QA"})
        self.db.scalar.side_effect=[self.projection.rev,self.projection.rev+1]
        async def check(): pass
        with patch("server.assistant.catalog_tools.lookup_specs",return_value=lookup):
            result=await self.bridge.execute("get_component_specs",args,call_id="c",check=check)
        self.assertEqual(result.status,"invalid_request");self.assertNotIn("catalog_records",result.data)
        self.bridge._read=Mock(return_value=lookup.model_dump(mode="json",by_alias=True))
        calls=0
        async def cancelled():
            nonlocal calls
            calls+=1
            if calls==2: raise TurnError("cancelled")
        with self.assertRaises(TurnError): await self.bridge.execute("get_component_specs",args,call_id="c",check=cancelled)

    def test_actor_fields_are_server_bound_and_foreign_project_body_is_not_read(self):
        args=CatalogLookupArgs(selector={"kind":"mpn","mpn":"QA"},view="identity")
        saved=record();store,lookup=saved_store(saved)
        with patch("server.assistant.catalog_tools.lookup_specs",return_value=lookup) as read:
            result=self.bridge._read("get_component_specs",args)
        self.assertEqual(read.call_args.args[1:3],(uuid.UUID(self.projection.board_id),self.scope["user_id"]))
        self.assertNotIn("view",read.call_args.args[3].model_dump())
        self.assertEqual(result["schema"],"catalog_identity/1");self.assertNotIn("attributes",result)
        store.owned.return_value.project_id=uuid.uuid4()
        detail=CatalogDetailArgs(part_id=saved.part_id,revision_id=saved.revision_id,section="overview")
        with self.assertRaises(HTTPException) as error:self.bridge._detail(store,detail)
        self.assertEqual(error.exception.status_code,404);store.record.assert_not_called()
        for model,value in [(CatalogLookupArgs,{"selector":{"kind":"mpn","mpn":"QA"},"owner_user_id":str(uuid.uuid4())}),(CatalogDetailArgs,{**detail.model_dump(),"board_id":str(uuid.uuid4())})]:
            with self.assertRaises(ValidationError):model.model_validate(value)
        self.assertEqual(CatalogSearchArgs.model_fields["outcome"].default,"met")

    def test_detail_fragments_reconstruct_exact_unicode_json_and_bind_cursor(self):
        note="\U0001f9ea"*4000
        saved=record(content(review_note=note));store,_lookup=saved_store(saved)
        args=CatalogDetailArgs(part_id=saved.part_id,revision_id=saved.revision_id,section="review_note",max_characters=1024)
        chunks=[];cursor=None
        while True:
            page=self.bridge._detail(store,args.model_copy(update={"cursor":cursor}))
            self.assertEqual(page.offset,len("".join(chunks)))
            self.assertFalse(page.fragment_is_full_section)
            chunks.append(page.content_fragment)
            if page.complete: break
            cursor=page.next_cursor
        value="".join(chunks)
        self.assertEqual(json.loads(value),note)
        self.assertEqual(hashlib.sha256(value.encode()).hexdigest(),page.section_sha256)
        for changed in [{"section":"identity_evidence"},{"max_characters":128},{"revision_id":uuid.uuid4()}]:
            with self.assertRaises(ValueError):self.bridge._detail(store,args.model_copy(update={"cursor":cursor,**changed}))
        for changed in [{"section":"conditions","attribute_index":None},{"section":"revision_evidence","source_index":None},{"section":"sources","attribute_index":0}]:
            with self.assertRaises(ValidationError):CatalogDetailArgs.model_validate({**args.model_dump(),**changed})

    async def test_overflow_does_not_return_values_or_cursor_for_an_undelivered_page(self):
        saved=record(content(review_note="x"*4000));_store,lookup=saved_store(saved)
        self.bridge.max_bytes=3000
        data=lookup.model_dump(mode="json",by_alias=True);data["next_cursor"]=str(uuid.uuid4())
        self.bridge._read=Mock(return_value=data)
        async def check(): pass
        result=await self.bridge.execute("get_component_specs",CatalogLookupArgs(selector={"kind":"part","part_id":saved.part_id}),call_id="c",check=check)
        self.assertEqual(result.status,"partial")
        recovery=result.data["result"]
        self.assertEqual(recovery["schema"],"catalog_tool_recovery/1")
        self.assertIsNone(recovery["next_cursor"]);self.assertNotIn("attributes",recovery)
        self.assertFalse(recovery["complete"])
        self.assertEqual(result.data["catalog_records"][0]["sha256"],lookup.record.sha256)
        self.assertEqual(result.data["catalog_records"][0]["manufacturer"],lookup.record.identity.manufacturer)
        self.assertEqual(result.data["catalog_records"][0]["package"],lookup.record.identity.package)
        self.assertLessEqual(len(json.dumps(packet(result),separators=(",",":")).encode()),self.bridge.max_bytes)

    async def test_toolset_dispatch_persists_real_bridge_evidence(self):
        saved=record();_store,lookup=saved_store(saved)
        self.bridge._read=Mock(return_value=lookup.model_dump(mode="json",by_alias=True))
        final={"schema":"dcp/1.0","kind":"assistant_response","board_id":self.projection.board_id,"rev":self.projection.rev,"answer_markdown":"Explicit source test; no engineering applicability assertion.","certainty":"insufficient_evidence","evidence_ids":["lookup"],"highlights":[],"actions":[],"limitations":["Explicit synthetic unit fixture"],"proposal_id":None}
        adapter=ScriptedAdapter([[ToolCall("select","select_toolset",{"toolset":"catalog"})],[ToolCall("lookup","get_component_specs",{"selector":{"kind":"part","part_id":str(saved.part_id)}})],[ToolCall("final","finish_answer",final)]])
        recorded=[]
        async def check():pass
        async def progress(_kind,_data):pass
        async def record_call(call,result,_elapsed):recorded.append((call,result))
        response,usage=await Orchestrator(self.projection,adapter,self.bridge.cursors,TurnBudget(),catalog=self.bridge).run(request_id="r",session_id="s",text="Inspect catalog",selected=[],viewport_um=None,history=[],check=check,record=record_call,progress=progress)
        self.assertEqual(response.evidence_ids,["lookup"])
        self.assertEqual(usage["active_toolset"],"catalog")
        self.assertEqual(recorded[1][1]["data"]["result"]["record"]["revision_id"],str(saved.revision_id))
        self.assertEqual(recorded[1][1]["data"]["catalog_records"][0]["part_id"],str(saved.part_id))
        model_lookup=next(item["result"] for item in adapter.inputs[2]["conversation"] if item.get("role")=="tool" and item.get("name")=="get_component_specs")
        self.assertEqual(model_lookup["data"]["model_view"],"catalog_tool_model_view/1")
        self.assertNotIn("record_bytes",model_lookup["data"]["result"]["record"])
        self.assertIn("record_bytes",recorded[1][1]["data"]["result"]["record"])
        self.assertTrue(model_lookup["data"]["result"]["attributes"][0]["attribute"]["citations"])
        self.assertTrue(model_lookup["data"]["result"]["provenance"]["sources"][0]["receipt"]["sha256"])
        self.assertNotIn("get_component_specs",{row["name"] for row in adapter.inputs[0]["tools"]})
        self.assertIn("get_component_specs",{row["name"] for row in adapter.inputs[1]["tools"]})

    async def test_independent_catalog_reads_execute_from_one_model_response(self):
        part_ids=[uuid.uuid4(),uuid.uuid4()]
        revision_ids=[uuid.uuid4(),uuid.uuid4()]
        scope={"status":"unspecified","conditions":[]}
        batch=[
            ToolCall("lookup","get_component_specs",{"selector":{"kind":"mpn","mpn":"QA"},"field_filter":[{"key":"voltage","rating_kind":"informational","bound":"exact","condition_scope":scope,"target_unit":"V"}],"expected_head_revision_id":None,"before":None,"limit":5,"view":"fields"}),
            ToolCall("search","search_component_catalog",{"manufacturer":None,"package":None,"mpn_contains":None,"constraints":[{"kind":"quantity","key":"voltage","rating_kind":"informational","bound":"exact","condition_scope":scope,"relation":"ge","value":"1","unit":"V"}],"outcome":"all","limit":5,"cursor":None}),
            ToolCall("compare","compare_component_specs",{"candidates":[{"part_id":str(part_id),"revision_id":str(revision_id),"expected_head_revision_id":str(revision_id)} for part_id,revision_id in zip(part_ids,revision_ids)],"fields":[{"kind":"quantity","key":"voltage","rating_kind":"informational","bound":"exact","condition_scope":scope,"target_unit":"V","preference":"lower"}]})]
        final={"schema":"dcp/1.0","kind":"assistant_response","board_id":self.projection.board_id,"rev":self.projection.rev,"answer_markdown":"The three requested source reads completed.","certainty":"insufficient_evidence","evidence_ids":["lookup","search","compare"],"highlights":[],"actions":[],"limitations":["Synthetic orchestration fixture"],"proposal_id":None}
        adapter=ScriptedAdapter([[ToolCall("select","select_toolset",{"toolset":"catalog"})],batch,[ToolCall("final","finish_answer",final)]])
        recorded=[];executed=[]
        async def execute(name,args,*,call_id,check):
            executed.append((name,call_id))
            return ToolResult(call_id=call_id,tool=name,board_id=self.projection.board_id,rev=self.projection.rev,status="ok",data={"schema":"catalog_tool/1","project_id":str(uuid.uuid4()),"result":{"schema":"catalog_test/1"},"catalog_records":[]},evidence=[f"catalog:{call_id}"],warnings=[])
        self.bridge.execute=execute
        async def check():pass
        async def progress(_kind,_data):pass
        async def record_call(call,result,_elapsed):recorded.append((call,result))
        response,usage=await Orchestrator(self.projection,adapter,self.bridge.cursors,TurnBudget(),catalog=self.bridge).run(request_id="r",session_id="s",text="Inspect independent catalog sources",selected=[],viewport_um=None,history=[],check=check,record=record_call,progress=progress)
        self.assertEqual([name for name,_call_id in executed],["get_component_specs","search_component_catalog","compare_component_specs"])
        self.assertEqual(response.evidence_ids,["lookup","search","compare"])
        self.assertEqual(usage["model_steps"],3)
        self.assertEqual(usage["tool_calls"],4)
        self.assertEqual(len(adapter.inputs),3)
        self.assertEqual(len(recorded),4)
        finish_schema=next(row["parameters"] for row in adapter.inputs[2]["tools"] if row["name"]=="finish_answer")
        self.assertEqual(finish_schema["properties"]["evidence_ids"]["items"]["enum"],["compare","lookup","search"])

    def test_detail_public_schemas_match_runtime(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        saved=record();store,_lookup=saved_store(saved)
        args=CatalogDetailArgs(part_id=saved.part_id,revision_id=saved.revision_id,section="overview")
        result=self.bridge._detail(store,args)
        for name,model,value,mode in [("component_spec_detail_request",CatalogDetailArgs,args,"validation"),("component_spec_detail_result",CatalogDetailResult,result,"serialization")]:
            schema=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema(mode=mode,by_alias=True)})
            Draft202012Validator(schema,format_checker=FormatChecker()).validate(value.model_dump(mode="json",by_alias=True))

    def test_source_indexes_follow_declared_references_even_if_bound_sources_are_reordered(self):
        saved=record();first=saved.review.sources[0]
        second=first.model_copy(deep=True,update={"document_id":uuid.uuid4(),"parse_id":uuid.uuid4()})
        reference=saved.review.content.sources[0].model_copy(deep=True,update={"document_id":second.document_id,"parse_id":second.parse_id})
        saved.review.sources=[second,first]
        saved.review.content.sources.append(reference)
        saved.review.content.identity_evidence.append(saved.review.content.identity_evidence[0].model_copy(update={"document_id":second.document_id}))
        saved=type(saved).model_validate_json(saved.model_dump_json(by_alias=True))
        args=CatalogDetailArgs(part_id=saved.part_id,revision_id=saved.revision_id,section="sources",source_index=0)
        self.assertEqual(section_value(saved,args)["document_id"],str(first.document_id))
        self.assertEqual(section_value(saved,args.model_copy(update={"section":"source_references"}))["document_id"],str(first.document_id))


if __name__ == "__main__":unittest.main()
