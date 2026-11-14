import ast
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import uuid

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.proposal_operations import OPERATION, OPERATION_PAYLOADS, CreateProposalRequest, ProposalIntent, prepare_intent
from server.domain.templates import rectangular_two_layer_board
from server.domain.serialization import to_payload
from server.services.pcb_service import PcbService


def uid():return str(uuid.uuid4())


class ProposalOperationTests(unittest.TestCase):
    def test_every_current_operation_has_a_closed_valid_payload_example(self):
        ids={key:uid() for key in ["component_id","definition_id","footprint_id","source_definition_id","source_footprint_id","net_id","class_id","net_class_id","terminal_id","track_id","via_id","zone_id","graphic_id","layer_id","end_layer_id","pad_id"]}
        def selected(*keys):return {key:ids[key] for key in keys}
        point={"x":1_000_000,"y":2_000_000};end={"x":2_000_000,"y":2_000_000}
        polygon=[point,end,{"x":2_000_000,"y":3_000_000}]
        samples={
            "replace_component_package":{**selected("component_id","source_definition_id","source_footprint_id","definition_id","footprint_id"),"terminal_map":{ids["terminal_id"]:ids["pad_id"]}},
            "add_builtin_library_entry":{**selected("definition_id","footprint_id"),"generic_type":"Explicit library type"},
            "edit_board_outline":{"vertices":polygon,"cutouts":[]},
            "set_rule":{"rule":"min_trace_width_nm","value_nm":200_000},
            "add_catalog_library_entry":{"component_definition_version_id":ids["definition_id"],"footprint_definition_version_id":ids["footprint_id"]},
            "remove_board_library_entry":selected("definition_id"),
            "add_graphic":{**selected("graphic_id","layer_id"),"kind":"line","points":[point,end]},
            "delete_graphic":selected("graphic_id"),
            "add_zone":{**selected("zone_id","net_id"),"layer_ids":[ids["layer_id"]],"outline":polygon},
            "delete_zone":selected("zone_id"),
            "create_net":{**selected("net_id"),"name":"Explicit net"},
            "create_net_class":{**selected("net_class_id"),"name":"Explicit class","track_width_nm":200_000,"clearance_nm":200_000,"via_diameter_nm":600_000,"via_drill_nm":300_000},
            "delete_net_class":selected("net_class_id"),
            "assign_net_class":selected("net_id","class_id"),
            "delete_net":selected("net_id"),
            "place_component":{**selected("component_id","definition_id","footprint_id"),"reference":"R1","position":point},
            "move_component":{**selected("component_id"),"position":point},
            "rotate_component":{**selected("component_id"),"rotation_degrees":90},
            "flip_component":selected("component_id"),
            "delete_component":selected("component_id"),
            "set_component_locked":{**selected("component_id"),"locked":True},
            "update_component_properties":{**selected("component_id"),"value":"1k","properties":{"Purpose":"Explicit fixture"}},
            "rename_net":{**selected("net_id"),"name":"Other net"},
            "assign_pad_to_net":selected("terminal_id","net_id"),
            "add_track_segment":{**selected("track_id","net_id","layer_id"),"width_nm":200_000,"start":point,"end":end},
            "delete_track":selected("track_id"),
            "restore_track":{**selected("track_id","net_id","layer_id"),"width_nm":200_000,"segments":[{"start":point,"end":end}]},
            "add_via":{**selected("via_id","net_id","end_layer_id"),"start_layer_id":ids["layer_id"],"position":point,"diameter_nm":600_000,"drill_nm":300_000},
            "delete_via":selected("via_id"),
        }
        self.assertEqual(set(samples),set(OPERATION_PAYLOADS))
        validator=Draft202012Validator(OPERATION.json_schema())
        for kind,payload in samples.items():
            item={"type":kind,"payload":payload}
            with self.subTest(kind=kind):
                OPERATION.validate_python(item)
                self.assertTrue(validator.is_valid(item))
                with self.assertRaises(ValidationError):OPERATION.validate_python({"type":kind,"payload":{**payload,"__unexpected":True}})
                self.assertFalse(validator.is_valid({"type":kind,"payload":{**payload,"__unexpected":True}}))

    def test_closed_registry_covers_the_canonical_command_kinds(self):
        source=Path(__file__).resolve().parents[1]/"src/server/domain/commands.py"
        function=next(node for node in ast.parse(source.read_text()).body if isinstance(node,ast.FunctionDef) and node.name=="apply_operation")
        kinds=set()
        for node in ast.walk(function):
            if isinstance(node,ast.Compare) and isinstance(node.left,ast.Name) and node.left.id=="kind":
                for value in node.comparators:
                    if isinstance(value,ast.Constant) and isinstance(value.value,str):kinds.add(value.value)
                    if isinstance(value,ast.Set):kinds.update(item.value for item in value.elts if isinstance(item,ast.Constant))
        self.assertEqual(set(OPERATION_PAYLOADS),kinds)
        schema=OPERATION.json_schema()
        Draft202012Validator.check_schema(schema)
        self.assertEqual(len(schema["oneOf"]),len(kinds))

    def test_no_authority_fields_or_opaque_payloads_are_accepted(self):
        operation={"type":"move_component","payload":{"component_id":uid(),"position":{"x":123,"y":-456}}}
        self.assertEqual(OPERATION.validate_python(operation).model_dump(mode="json"),operation)
        invalid=[{**operation,"approved":True},{**operation,"operation_id":uid()},{**operation,"type":"execute_sql"},{**operation,"payload":{**operation["payload"],"skip_drc":True}},{**operation,"payload":{**operation["payload"],"position":{"x":True,"y":0}}},{**operation,"payload":{**operation["payload"],"position":{"x":1.5,"y":0}}},{**operation,"payload":{**operation["payload"],"position":{"x":2**53,"y":0}}}]
        for item in invalid:
            with self.subTest(item=item),self.assertRaises(ValidationError):OPERATION.validate_python(item)
        body={"client_request_id":uid(),"expected_revision_id":uid(),"rationale":"Inspect exact edits","expected_benefit":"Claim only","risks":[],"operations":[operation]}
        with self.assertRaisesRegex(ValueError,"bound preparation base"):
            prepare_intent(Mock(),Mock(),uuid.uuid4(),CreateProposalRequest.model_validate(body))
        for field in ["owner_user_id","project_id","approval_token"]:
            with self.assertRaises(ValidationError):CreateProposalRequest.model_validate({**body,field:uid()})

    def test_omission_null_and_mapping_collisions_are_not_silently_coerced(self):
        op={"type":"update_component_properties","payload":{"component_id":uid(),"value":""}}
        self.assertEqual(OPERATION.validate_python(op).payload.value,"")
        schema=OPERATION.json_schema();validator=Draft202012Validator(schema)
        for payload in [{"component_id":uid()},{"component_id":uid(),"value":None},{"component_id":uid(),"properties":{" a":"x","a ":"y"}}]:
            with self.assertRaises(ValidationError):OPERATION.validate_python({**op,"payload":payload})
        self.assertFalse(validator.is_valid({**op,"payload":{"component_id":uid(),"value":None}}))
        self.assertFalse(validator.is_valid({**op,"payload":{"component_id":uid()}}))
        self.assertNotIn("default",schema["$defs"]["UpdateProperties"]["properties"]["value"])
        component,pad=uid(),uid()
        payload={"component_id":component,"source_definition_id":uid(),"source_footprint_id":uid(),"definition_id":uid(),"footprint_id":uid(),"terminal_map":{pad:uid(),pad.upper():uid()}}
        with self.assertRaises(ValidationError):OPERATION.validate_python({"type":"replace_component_package","payload":payload})
        payload["terminal_map"]={uid():pad,uid():pad}
        with self.assertRaises(ValidationError):OPERATION.validate_python({"type":"replace_component_package","payload":payload})
        self.assertIsNone(OPERATION.validate_python({"type":"assign_pad_to_net","payload":{"terminal_id":uid(),"net_id":None}}).payload.net_id)

    def test_shape_and_geometry_bounds_precede_canonical_semantic_checks(self):
        for item in [{"type":"add_via","payload":{"via_id":uid(),"net_id":uid(),"position":{"x":0,"y":0},"start_layer_id":uid(),"end_layer_id":uid(),"diameter_nm":100,"drill_nm":100}}, {"type":"add_zone","payload":{"zone_id":uid(),"layer_ids":[uid()],"outline":[{"x":0,"y":0},{"x":1,"y":0},{"x":1,"y":1}]}}, {"type":"add_graphic","payload":{"graphic_id":uid(),"layer_id":uid(),"kind":"line","points":[{"x":0,"y":0},{"x":1,"y":0},{"x":1,"y":1}]}}]:
            with self.subTest(item=item),self.assertRaises(ValidationError):OPERATION.validate_python(item)

    def test_typed_placement_prepares_once_and_revalidates_mutated_models(self):
        board=rectangular_two_layer_board("Proposal intent QA",100_000_000,80_000_000)
        revision=uuid.uuid4();db=Mock();service=PcbService(db)
        service.revision_for_board=Mock(return_value=SimpleNamespace(revision_id=revision,canonical_payload=to_payload(board),revision=1))
        actor=SimpleNamespace(project_id=uuid.uuid4())
        intent=ProposalIntent(rationale="Place an explicitly selected part",expected_benefit="User-selected placement",risks=["Source identity is not board applicability"],operations=[{"type":"place_component","payload":{"component_id":uid(),"definition_id":str(board.component_definitions[0].id),"footprint_id":str(board.footprint_definitions[0].id),"reference":"R1","position":{"x":50_000_000,"y":40_000_000}}}])
        prepared=prepare_intent(service,actor,revision,intent)
        self.assertIn("terminal_ids",prepared[0]["payload"])
        self.assertEqual(to_payload(service.preview(actor,revision,prepared)[0]),to_payload(service.preview(actor,revision,prepared)[0]))
        intent.operations[0].payload.position.x=True
        with self.assertRaises(ValidationError):prepare_intent(service,actor,revision,intent)
        db.commit.assert_not_called();db.add.assert_not_called()

    def test_intent_byte_bounds_and_generated_schema_parity(self):
        operation={"type":"delete_component","payload":{"component_id":uid()}}
        with self.assertRaises(ValidationError):
            ProposalIntent(rationale="Inspect",expected_benefit="Claim only",risks=["🧪"*4000]*16,operations=[operation])
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        for name,schema in [("edit_proposal_operation",OPERATION.json_schema()),("edit_proposal_intent",ProposalIntent.model_json_schema()),("edit_proposal_create",CreateProposalRequest.model_json_schema())]:
            actual=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(actual,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**schema})
            Draft202012Validator.check_schema(actual)
