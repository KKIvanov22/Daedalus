from dataclasses import fields, replace
import unittest
import uuid

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.proposal_operations import OPERATION
from server.domain.board import DesignConstraints
from server.domain.commands import CommandError, apply_operations
from server.domain.design_rules import DESIGN_RULE_MINIMUMS, JSON_SAFE_INTEGER
from server.domain.serialization import to_payload
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation import evaluate_editor_board


class DesignRuleTests(unittest.TestCase):
    def setUp(self):
        self.board=rectangular_two_layer_board("Rules QA",20_000_000,20_000_000)

    def command(self,payload):
        return {"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"set_rule","payload":payload}

    def test_every_canonical_rule_has_matching_runtime_and_schema_bounds(self):
        self.assertEqual(set(DESIGN_RULE_MINIMUMS),{item.name for item in fields(DesignConstraints)})
        validator=Draft202012Validator(OPERATION.json_schema())
        for rule,minimum in DESIGN_RULE_MINIMUMS.items():
            for value in [minimum,JSON_SAFE_INTEGER]:
                payload={"rule":rule,"value_nm":value}
                OPERATION.validate_python({"type":"set_rule","payload":payload})
                self.assertTrue(validator.is_valid({"type":"set_rule","payload":payload}))
                changed=apply_operations(self.board,[self.command(payload)])
                self.assertEqual(getattr(changed.constraints,rule),value)
                self.assertNotEqual(to_payload(changed),to_payload(self.board))
            for value in [minimum-1,True,1.5,"1",None,JSON_SAFE_INTEGER+1]:
                payload={"rule":rule,"value_nm":value}
                with self.subTest(rule=rule,value=value):
                    with self.assertRaises(ValidationError):OPERATION.validate_python({"type":"set_rule","payload":payload})
                    self.assertFalse(validator.is_valid({"type":"set_rule","payload":payload}))
                    with self.assertRaises(CommandError):apply_operations(self.board,[self.command(payload)])

    def test_rule_edits_are_closed_and_invalid_versions_are_not_coerced(self):
        for payload in [{"rule":"unknown","value_nm":100},{"rule":"min_trace_width_nm","value_nm":100,"skip_checks":True}, {"rule":[],"value_nm":1}]:
            with self.assertRaises(CommandError):apply_operations(self.board,[self.command(payload)])
        for version in [True,1.0,"1",2,None]:
            with self.assertRaises(CommandError):apply_operations(self.board,[{**self.command({"rule":"min_trace_width_nm","value_nm":200_000}),"operation_version":version}])

    def test_new_rule_changes_actual_drc_and_preserves_original_board(self):
        net=uuid.uuid4()
        board=apply_operations(self.board,[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"create_net","payload":{"net_id":str(net),"name":"SIGNAL"}},
            {"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"add_track_segment","payload":{"track_id":str(uuid.uuid4()),"net_id":str(net),"layer_id":str(self.board.layers[0].id),"width_nm":200_000,"start":{"x":5_000_000,"y":5_000_000},"end":{"x":10_000_000,"y":5_000_000}}}])
        before=to_payload(board)
        changed=apply_operations(board,[self.command({"rule":"min_trace_width_nm","value_nm":250_000})])
        baseline,_=evaluate_editor_board(board)
        proposed,_=evaluate_editor_board(changed)
        self.assertFalse(any(item.message_code=="trace_too_thin" for item in baseline.violations))
        self.assertTrue(any(item.message_code=="trace_too_thin" for item in proposed.violations))
        self.assertEqual(to_payload(board),before)
        invalid=replace(board,constraints=replace(board.constraints,min_trace_width_nm=-1))
        report,_=evaluate_editor_board(invalid)
        self.assertTrue(any(item.message_code=="invalid_design_constraint" for item in report.violations))
