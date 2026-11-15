from dataclasses import replace
import json
from pathlib import Path
import unittest
from typing import get_args
import uuid

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.context import BoardProjection
from server.assistant.dcp import packet
from server.assistant.edit_targets import EditCollection, EditTargetPage, EditTargetsPage, GetEditTargetArgs, ListEditTargetsArgs
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.domain.board_changes import canonical_json, content_hash
from server.domain.commands import apply_operations
from server.domain.serialization import to_payload
from server.domain.templates import rectangular_two_layer_board


class ExactEditTargetTests(unittest.TestCase):
    def setUp(self):
        board=rectangular_two_layer_board("Exact target QA",100_000_000,80_000_000)
        self.components=[uuid.uuid4() for _ in range(3)]
        board=apply_operations(board,[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"place_component","payload":{
            "component_id":str(identifier),"definition_id":str(board.component_definitions[0].id),"footprint_id":str(board.footprint_definitions[0].id),
            "reference":f"R{index+1}","position":{"x":30_000_001+index*20_000_000,"y":40_000_003}}} for index,identifier in enumerate(self.components)])
        self.board=replace(board,components=[replace(board.components[0],definition_version=None,properties={str(index):"μ🙂"*500 for index in range(8)}),*board.components[1:]])
        self.projection=BoardProjection(self.board)
        self.owner=uuid.uuid4()
        self.tools=ReadTools(self.projection,CursorCodec("exact-test-secret"),owner_user_id=self.owner,max_bytes=4500)

    def read(self,tool="get_edit_target",**fields):
        return packet(self.tools.execute(ReadRequest(expected_rev=self.board.revision,tool=tool,collection="components",target=str(self.components[0]),**fields),call_id="exact-call"))

    def test_exact_preimage_preserves_submicrometre_values_zero_and_explicit_null(self):
        result=self.read(fields=["position","rotation_degrees","definition_version","fitted","locked"])
        self.assertEqual(result["status"],"ok")
        data=result["data"]
        self.assertEqual(json.loads(data["content_fragment"]),{"position":{"x":30_000_001,"y":40_000_003},"rotation_degrees":0,"definition_version":None,"fitted":True,"locked":False})
        self.assertTrue(data["fragment_is_full_section"])
        self.assertEqual(data["entity_sha256"],content_hash(to_payload(self.board.components[0])))
        self.assertEqual(data["section_sha256"],content_hash(json.loads(data["content_fragment"])))
        self.assertEqual(data["authority"],"read_only")
        self.assertEqual(self.projection.component("R1").pos_um,(30000,40000))

    def test_unicode_sections_are_lossless_owned_byte_bounded_and_never_skip_omitted_content(self):
        fragments=[];cursor=None;offset=0;last=None
        for _ in range(100):
            result=self.read(fields=["properties"],cursor=cursor,max_characters=4096)
            self.assertLessEqual(len(json.dumps(result,separators=(",",":")).encode()),4500)
            data=result["data"];EditTargetPage.model_validate(data)
            self.assertEqual(data["offset"],offset)
            fragment=data["content_fragment"];self.assertGreater(len(fragment),0)
            fragments.append(fragment);offset+=len(fragment);last=data
            if data["complete"]:break
            self.assertEqual(result["status"],"partial");self.assertFalse(data["fragment_is_full_section"])
            cursor=data["next_cursor"];self.assertIsNotNone(cursor)
        else:self.fail("Exact section did not complete within its finite fixture")
        full="".join(fragments)
        self.assertEqual(full,canonical_json({"properties":self.board.components[0].properties}))
        self.assertEqual(last["section_characters"],len(full));self.assertEqual(last["section_sha256"],content_hash(json.loads(full)))
        self.assertFalse(last["fragment_is_full_section"])

    def test_cursors_bind_owner_target_field_selection_and_requested_size(self):
        first=self.read(fields=["properties"],max_characters=128)
        cursor=first["data"]["next_cursor"]
        for changed in [{"fields":["value"]},{"max_characters":129},{"cursor":cursor+"tampered"}]:
            result=self.read(**{"fields":["properties"],"max_characters":128,"cursor":cursor,**changed})
            self.assertEqual(result["status"],"invalid_request")
        other=ReadTools(self.projection,CursorCodec("exact-test-secret"),owner_user_id=uuid.uuid4())
        result=other.execute(ReadRequest(expected_rev=self.board.revision,tool="get_edit_target",collection="components",target=str(self.components[0]),fields=["properties"],max_characters=128,cursor=cursor))
        self.assertEqual(result.status,"invalid_request")
        self.assertEqual(self.read(fields=["*"])["status"],"invalid_request")
        self.assertEqual(self.read(fields=["position","position"])["status"],"invalid_request")

    def test_every_canonical_collection_has_real_identity_discovery_and_stable_pages(self):
        for collection in get_args(EditCollection):
            result=self.tools.execute(ReadRequest(expected_rev=self.board.revision,tool="list_edit_targets",collection=collection,limit=50),call_id="inventory")
            self.assertEqual(result.status,"ok",collection)
            page=EditTargetsPage.model_validate(result.data)
            expected=[self.board] if collection=="board" else getattr(self.board,collection)
            self.assertEqual([str(item.id) for item in page.targets],[str(item.id) for item in expected])
        seen=[];cursor=None
        for _ in range(3):
            result=self.tools.execute(ReadRequest(expected_rev=self.board.revision,tool="list_edit_targets",collection="components",limit=1,cursor=cursor))
            seen.extend(item["id"] for item in result.data["targets"]);cursor=result.data["next_cursor"]
        self.assertIsNone(cursor);self.assertEqual(seen,list(map(str,self.components)))
        discovery=self.read(fields=[])["data"]
        self.assertIn("position",discovery["available_fields"]);self.assertIsNone(discovery["content_fragment"])

    def test_fragmented_labels_are_explicit_and_field_reads_retain_the_full_source(self):
        text="Long 🙂 source label "*50
        board=replace(self.board,components=[replace(self.board.components[0],reference=text),*self.board.components[1:]])
        self.tools=ReadTools(BoardProjection(board),CursorCodec("exact-test-secret"),owner_user_id=self.owner)
        inventory=self.tools.execute(ReadRequest(expected_rev=board.revision,tool="list_edit_targets",collection="components",query=str(self.components[0])))
        row=inventory.data["targets"][0]
        self.assertEqual(row["label_fragment"],text[:160]);self.assertFalse(row["label_complete"])
        self.assertEqual(json.loads(self.read(fields=["reference"],max_characters=4096)["data"]["content_fragment"])["reference"],text)

    def test_board_field_discovery_excludes_collections_and_reads_actual_constraints(self):
        result=self.tools.execute(ReadRequest(expected_rev=self.board.revision,tool="get_edit_target",collection="board",target=str(self.board.id),fields=["constraints"]))
        self.assertEqual(result.status,"ok");self.assertEqual(result.data["entity_hash_scope"],"board_fields")
        self.assertEqual(json.loads(result.data["content_fragment"]),{"constraints":to_payload(self.board.constraints)})
        denied=self.tools.execute(ReadRequest(expected_rev=self.board.revision,tool="get_edit_target",collection="board",target=str(self.board.id),fields=["components"]))
        self.assertEqual(denied.status,"invalid_request")
        self.assertEqual(self.tools.execute(ReadRequest(expected_rev=self.board.revision-1,tool="list_edit_targets",collection="components")).status,"stale_revision")

    def test_invalid_scopes_limits_and_closed_generated_contracts(self):
        self.assertEqual(ReadTools(self.projection,CursorCodec("secret")).execute(ReadRequest(expected_rev=self.board.revision,tool="get_edit_target",collection="components",target=str(self.components[0]))).status,"invalid_request")
        self.assertEqual(self.read(fields=["missing"])["status"],"invalid_request")
        for values in [{"max_characters":True},{"max_characters":127},{"fields":["x"]*17},{"owner_user_id":str(self.owner)}]:
            with self.assertRaises(ValidationError):GetEditTargetArgs.model_validate({"collection":"components","target":str(self.components[0]),**values})
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        for name,model in [("edit_target_request",GetEditTargetArgs),("edit_targets_request",ListEditTargetsArgs),("edit_target",EditTargetPage),("edit_targets",EditTargetsPage)]:
            schema=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema()})
            Draft202012Validator.check_schema(schema);self.assertFalse(schema["additionalProperties"])
