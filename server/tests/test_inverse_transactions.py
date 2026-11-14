import copy
from dataclasses import replace
import json
from pathlib import Path
import unittest
import uuid

from pydantic import ValidationError
from jsonschema import Draft202012Validator

from server.assistant.proposal_operations import OPERATION_PAYLOADS
from server.domain.board import LayerKind
from server.domain.commands import CommandError, apply_operations
from server.domain.geometry import LineSegment, Point2D
from server.domain.inverse_transactions import InverseTransaction, apply_inverse, board_fingerprint, make_inverse
from server.domain.serialization import from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board


def op(kind,payload):
    return {"operation_id":str(uuid.uuid4()),"operation_version":1,"type":kind,"payload":payload}


class InverseTransactionTests(unittest.TestCase):
    def setUp(self):
        self.empty=rectangular_two_layer_board("Exact inverse QA",100_000_000,80_000_000)
        self.definition,self.footprint=self.empty.component_definitions[0],self.empty.footprint_definitions[0]
        copper=sorted((layer for layer in self.empty.layers if layer.kind in {LayerKind.COPPER_SIGNAL,LayerKind.COPPER_PLANE}),key=lambda layer:layer.order)
        self.net,self.unused_net,self.net_class=uuid.uuid4(),uuid.uuid4(),uuid.uuid4()
        self.component,self.second,self.trace,self.via,self.zone,self.graphic=[uuid.uuid4() for _ in range(6)]
        self.class_payload={"net_class_id":str(self.net_class),"name":"Class QA","track_width_nm":200_000,"clearance_nm":200_000,"via_diameter_nm":600_000,"via_drill_nm":300_000}
        self.place={"component_id":str(self.component),"definition_id":str(self.definition.id),"footprint_id":str(self.footprint.id),"reference":"R1","position":{"x":30_000_001,"y":40_000_003},"value":"4.7k","properties":{"Purpose":"Exact imported metadata é"}}
        self.track_payload={"track_id":str(self.trace),"net_id":str(self.net),"layer_id":str(self.empty.layers[0].id),"width_nm":250_000,"start":{"x":5_000_000,"y":5_000_000},"end":{"x":10_000_000,"y":5_000_000}}
        self.via_payload={"via_id":str(self.via),"net_id":str(self.net),"position":{"x":15_000_000,"y":5_000_000},"start_layer_id":str(copper[0].id),"end_layer_id":str(copper[-1].id),"diameter_nm":600_000,"drill_nm":300_000}
        self.zone_payload={"zone_id":str(self.zone),"net_id":str(self.net),"layer_ids":[str(self.empty.layers[0].id)],"outline":[{"x":70_000_000,"y":10_000_000},{"x":90_000_000,"y":10_000_000},{"x":90_000_000,"y":30_000_000},{"x":70_000_000,"y":30_000_000}]}
        self.graphic_payload={"graphic_id":str(self.graphic),"layer_id":str(self.empty.layers[0].id),"kind":"line","points":[{"x":60_000_000,"y":10_000_000},{"x":60_000_000,"y":12_000_000}]}
        self.board=apply_operations(self.empty,[op("create_net_class",self.class_payload),op("create_net",{"net_id":str(self.net),"name":"SIGNAL"}),
            op("create_net",{"net_id":str(self.unused_net),"name":"UNUSED"}),op("place_component",self.place),
            op("place_component",{**self.place,"component_id":str(self.second),"reference":"R2","position":{"x":50_000_000,"y":40_000_000}}),
            op("add_track_segment",self.track_payload),op("add_via",self.via_payload),op("add_zone",self.zone_payload),op("add_graphic",self.graphic_payload)])
        self.board=apply_operations(self.board,[op("assign_pad_to_net",{"terminal_id":str(terminal.id),"net_id":str(self.net)}) for terminal in self.board.terminals])
        # Preserve data that a re-created editor placement would otherwise lose.
        self.board.components[0]=replace(self.board.components[0],fitted=False,definition_version=None,footprint_version=None)
        self.board.terminals[0]=replace(self.board.terminals[0],position=Point2D(self.board.terminals[0].position.x+1,self.board.terminals[0].position.y))

    def assert_roundtrip(self,before,operations):
        original=to_payload(before)
        committed=apply_operations(before,operations)
        current=to_payload(committed)
        journal=make_inverse(before,committed)
        restored=apply_inverse(committed,InverseTransaction.model_validate_json(journal.model_dump_json()))
        expected=copy.deepcopy(original)
        expected["revision"]=committed.revision+1
        self.assertEqual(to_payload(restored),expected)
        self.assertEqual(to_payload(before),original)
        self.assertEqual(to_payload(committed),current)
        self.assertEqual(board_fingerprint(to_payload(restored)),journal.restored_sha256)
        return committed,journal

    def test_exact_inverse_for_every_canonical_command_kind(self):
        b=self.board
        component_id={"component_id":str(self.component)}
        restore_track={key:value for key,value in self.track_payload.items() if key not in {"start","end"}}
        restore_track["segments"]=[{"start":self.track_payload["start"],"end":self.track_payload["end"]}]
        removed_library=replace(self.empty,component_definitions=self.empty.component_definitions[1:],footprint_definitions=self.empty.footprint_definitions[1:])
        target_definition=replace(self.definition,id=uuid.uuid4(),version=2)
        target_footprint=replace(self.footprint,id=uuid.uuid4(),version=2,pads=tuple(replace(pad,id=uuid.uuid4(),local_position=Point2D(pad.local_position.x+500_000,pad.local_position.y)) for pad in self.footprint.pads))
        package_board=replace(b,component_definitions=[*b.component_definitions,target_definition],footprint_definitions=[*b.footprint_definitions,target_footprint])
        cases={
            "set_rule":(b,{"rule":"min_trace_width_nm","value_nm":200_000}),
            "replace_component_package":(package_board,{**component_id,"source_definition_id":str(self.definition.id),"source_footprint_id":str(self.footprint.id),"definition_id":str(target_definition.id),"footprint_id":str(target_footprint.id),"terminal_map":{str(terminal.id):str(pad.id) for terminal,pad in zip(b.terminals[:2],target_footprint.pads,strict=True)}}),
            "add_builtin_library_entry":(removed_library,{"generic_type":self.definition.generic_type,"definition_id":str(self.definition.id),"footprint_id":str(self.footprint.id)}),
            "add_catalog_library_entry":(removed_library,{"component_definition":to_payload(self.definition),"footprint_definition":to_payload(self.footprint)}),
            "remove_board_library_entry":(self.empty,{"definition_id":str(self.definition.id),"footprint_id":str(self.footprint.id)}),
            "edit_board_outline":(b,{"vertices":[{"x":1,"y":0},{"x":100_000_000,"y":0},{"x":100_000_000,"y":80_000_000},{"x":0,"y":80_000_000}]}),
            "create_net":(b,{"net_id":str(uuid.uuid4()),"name":"NEW"}),
            "delete_net":(b,{"net_id":str(self.unused_net)}),
            "rename_net":(b,{"net_id":str(self.net),"name":"RENAMED"}),
            "create_net_class":(self.empty,self.class_payload),
            "delete_net_class":(b,{"net_class_id":str(self.net_class)}),
            "assign_net_class":(b,{"net_id":str(self.net),"class_id":str(self.net_class)}),
            "place_component":(self.empty,self.place),
            "move_component":(b,{**component_id,"position":{"x":35_000_007,"y":45_000_009}}),
            "rotate_component":(b,{**component_id,"rotation_degrees":73}),
            "flip_component":(b,component_id),
            "delete_component":(b,component_id),
            "set_component_locked":(b,{**component_id,"locked":True}),
            "update_component_properties":(b,{**component_id,"value":"","properties":{}}),
            "assign_pad_to_net":(b,{"terminal_id":str(b.terminals[0].id),"net_id":None}),
            "add_track_segment":(apply_operations(b,[op("delete_track",{"track_id":str(self.trace)})]),self.track_payload),
            "delete_track":(b,{"track_id":str(self.trace)}),
            "restore_track":(apply_operations(b,[op("delete_track",{"track_id":str(self.trace)})]),restore_track),
            "add_via":(apply_operations(b,[op("delete_via",{"via_id":str(self.via)})]),self.via_payload),
            "delete_via":(b,{"via_id":str(self.via)}),
            "add_zone":(apply_operations(b,[op("delete_zone",{"zone_id":str(self.zone)})]),self.zone_payload),
            "delete_zone":(b,{"zone_id":str(self.zone)}),
            "add_graphic":(apply_operations(b,[op("delete_graphic",{"graphic_id":str(self.graphic)})]),self.graphic_payload),
            "delete_graphic":(b,{"graphic_id":str(self.graphic)}),
        }
        self.assertEqual(set(cases),set(OPERATION_PAYLOADS))
        for kind,(before,payload) in cases.items():
            with self.subTest(kind=kind):self.assert_roundtrip(before,[op(kind,payload)])

    def test_dependent_deletions_and_library_order_restore_as_one_new_revision(self):
        operations=[op("delete_component",{"component_id":str(item.id)}) for item in self.board.components]
        operations += [op("delete_track",{"track_id":str(self.trace)}),op("delete_via",{"via_id":str(self.via)}),op("delete_zone",{"zone_id":str(self.zone)}),
            op("delete_net",{"net_id":str(self.net)}),op("remove_board_library_entry",{"definition_id":str(self.definition.id),"footprint_id":str(self.footprint.id)})]
        committed,journal=self.assert_roundtrip(self.board,operations)
        self.assertFalse(committed.components)
        self.assertTrue({"components","terminals","nets","traces","vias","zones","component_definitions","footprint_definitions"}.issubset({item.collection for item in journal.operations if hasattr(item,"collection")}))

    def test_imported_route_geometry_is_restored_exactly_instead_of_recreated(self):
        self.board.traces[0]=replace(self.board.traces[0],segments=(LineSegment(Point2D(5_000_001,5_000_003),Point2D(7_000_007,6_000_009)),))
        self.assert_roundtrip(self.board,[op("delete_track",{"track_id":str(self.trace)})])

    def test_stale_wrong_board_or_tampered_preconditions_and_journals_fail_without_mutation(self):
        current,journal=self.assert_roundtrip(self.board,[op("delete_component",{"component_id":str(self.component)})])
        original=to_payload(current)
        for changed in [replace(current,revision=current.revision+1),replace(current,id=uuid.uuid4()),replace(current,name="Unrelated edit")]:
            with self.assertRaisesRegex(CommandError,"conflicts"):apply_inverse(changed,journal)
        raw=journal.model_dump(mode="python")
        raw["operations"][0]["expected_sha256"]="0"*64
        with self.assertRaisesRegex(CommandError,"precondition"):apply_inverse(current,InverseTransaction.model_validate(raw))
        raw=journal.model_dump(mode="python")
        raw["restored_sha256"]="0"*64
        with self.assertRaisesRegex(CommandError,"bound preimage"):apply_inverse(current,InverseTransaction.model_validate(raw))
        journal.operations[0].expected_sha256="invalid"
        with self.assertRaises(ValidationError):apply_inverse(current,journal)
        self.assertEqual(to_payload(current),original)

    def test_closed_journal_rejects_duplicate_targets_authority_and_noop(self):
        current,journal=self.assert_roundtrip(self.board,[op("move_component",{"component_id":str(self.component),"position":{"x":35_000_000,"y":45_000_000}})])
        raw=journal.model_dump(mode="python")
        for malformed in [{**raw,"approved":True},{**raw,"operations":[]},{**raw,"expected_revision":True},{**raw,"operations":[raw["operations"][0]]*2}]:
            with self.assertRaises(ValidationError):InverseTransaction.model_validate(malformed)
        with self.assertRaises(ValueError):make_inverse(self.board,replace(self.board,revision=self.board.revision+1))
        with self.assertRaises(CommandError):make_inverse(self.board,replace(self.board,revision=self.board.revision+2))
        # A journal cannot be submitted as a canonical model/editor operation.
        with self.assertRaisesRegex(CommandError,"Unsupported operation type"):
            apply_operations(current,[op("apply_inverse",journal.model_dump(mode="json"))])

    def test_schema_parity_and_structurally_invalid_preimage_rejected(self):
        schema=json.loads((Path(__file__).resolve().parents[2]/"docs/assistant/board_inverse.schema.json").read_text())
        self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://daedalus.local/schemas/board_inverse/1",**InverseTransaction.model_json_schema()})
        Draft202012Validator.check_schema(schema)
        committed,journal=self.assert_roundtrip(self.board,[op("set_rule",{"rule":"min_trace_width_nm","value_nm":250_000})])
        Draft202012Validator(schema).validate(journal.model_dump(mode="json"))
        invalid=replace(self.board,terminals=[])
        with self.assertRaisesRegex(CommandError,"structurally invalid"):
            make_inverse(invalid,apply_operations(invalid,[op("set_rule",{"rule":"min_trace_width_nm","value_nm":250_000})]))
