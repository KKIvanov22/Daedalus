from copy import deepcopy
import json
from pathlib import Path
import unittest
import uuid

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.orchestrator import strict_schema
from server.assistant.proposal_operations import OPERATION_PAYLOADS, ProposalIntent
from server.assistant.proposal_wire import MAX_WIRE_BYTES, proposal_wire_contract
from test_proposal_operations import operation_samples


def intent(kind,payload):
    return {"rationale":"Inspect exact canonical changes","expected_benefit":"Explicit claim, not established evidence","risks":["No simulation was requested"],"operations":[{"type":kind,"payload":payload}]}


class ProposalWireTests(unittest.TestCase):
    def test_every_canonical_command_roundtrips_presence_and_validates_its_closed_provider_schema(self):
        samples=operation_samples()
        for kind,payload in samples.items():
            with self.subTest(kind=kind):
                contract=proposal_wire_contract([kind]);body=intent(kind,payload)
                wire=contract.encode(body)
                canonical=ProposalIntent.model_validate(body).model_dump(mode="json",exclude_unset=True)
                self.assertEqual(contract.decode(wire).model_dump(mode="json",exclude_unset=True),canonical)
                schema=strict_schema(contract.model)
                Draft202012Validator.check_schema(schema);Draft202012Validator(schema).validate(wire)
                self.assertNotIn('"$ref"',json.dumps(schema))
                self.assert_closed(schema)
                wire["operations"][0]["payload"]["approval_token"]="forbidden"
                with self.assertRaises(ValidationError):contract.decode(wire)

    def test_generated_full_registry_contract_matches_runtime_source(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        actual=json.loads((root/"edit_proposal_model_intent.schema.json").read_text())
        expected={"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://daedalus.local/schemas/edit_proposal_model_intent/1",**proposal_wire_contract(list(OPERATION_PAYLOADS)).model.model_json_schema()}
        self.assertEqual(actual,expected);Draft202012Validator.check_schema(actual)

    def assert_closed(self,value):
        if isinstance(value,dict):
            if value.get("type")=="object":
                self.assertFalse(value["additionalProperties"])
                self.assertEqual(set(value["required"]),set(value.get("properties",{})))
            for child in value.values():self.assert_closed(child)
        elif isinstance(value,list):
            for child in value:self.assert_closed(child)

    def test_mixed_operation_selection_covers_the_full_registry_and_is_deterministic(self):
        names=list(OPERATION_PAYLOADS);contract=proposal_wire_contract(names)
        self.assertIs(contract,proposal_wire_contract(list(reversed(names))))
        body=intent("move_component",{})
        body["operations"]=[{"type":kind,"payload":payload} for kind,payload in operation_samples().items()]
        wire=contract.encode(body)
        self.assertEqual(len(wire["operations"]),len(names))
        self.assertEqual(contract.decode(wire).model_dump(mode="json",exclude_unset=True),ProposalIntent.model_validate(body).model_dump(mode="json",exclude_unset=True))
        for invalid in [[],[names[0],names[0]],["execute_sql"],"move_component",[True],None]:
            with self.assertRaises(ValueError):proposal_wire_contract(invalid)
        narrow=proposal_wire_contract(["delete_component"])
        with self.assertRaises(ValueError):narrow.encode(body)
        with self.assertRaises(ValidationError):narrow.decode(wire)

    def test_omitted_empty_zero_false_and_explicit_null_remain_distinct(self):
        samples=operation_samples()
        cases=[("update_component_properties",{**samples["update_component_properties"],"value":"","properties":{}}),
            ("update_component_properties",{"component_id":samples["place_component"]["component_id"],"value":""}),
            ("set_component_locked",{**samples["set_component_locked"],"locked":False}),
            ("rotate_component",{**samples["rotate_component"],"rotation_degrees":0}),
            ("assign_pad_to_net",{**samples["assign_pad_to_net"],"net_id":None}),
            ("assign_net_class",{**samples["assign_net_class"],"class_id":None}),
            ("create_net",{**samples["create_net"],"class_id":None}),
            ("edit_board_outline",{"vertices":samples["edit_board_outline"]["vertices"]}),
            ("place_component",{**samples["place_component"],"position":{"x":30_000_001,"y":40_000_003},"rotation_degrees":0,"properties":{},"terminal_ids":{}})]
        for kind,payload in cases:
            with self.subTest(kind=kind,payload=payload):
                contract=proposal_wire_contract([kind]);body=intent(kind,payload)
                self.assertEqual(contract.decode(contract.encode(body)).model_dump(mode="json",exclude_unset=True),ProposalIntent.model_validate(body).model_dump(mode="json",exclude_unset=True))
        contract=proposal_wire_contract(["update_component_properties"])
        wire=contract.encode(intent("update_component_properties",cases[1][1]))
        self.assertEqual(wire["operations"][0]["payload"]["properties"],{"present":False})
        for invalid in [{"present":False,"value":[]},{"present":True},{"present":True,"value":None},{"present":1,"value":[]},{"present":0},{"present":"false"}]:
            changed=deepcopy(wire);changed["operations"][0]["payload"]["properties"]=invalid
            with self.subTest(invalid=invalid),self.assertRaises(ValidationError):contract.decode(changed)

    def test_typed_maps_normalize_keys_before_duplicate_checks_and_preserve_unicode(self):
        kind="update_component_properties";contract=proposal_wire_contract([kind])
        body=intent(kind,{"component_id":str(uuid.uuid4()),"properties":{" μ🙂 ":"", "source":"μ🙂"*400}})
        wire=contract.encode(body)
        entries=wire["operations"][0]["payload"]["properties"]["value"]
        self.assertEqual(entries[0],{"key":"μ🙂","value":""})
        self.assertEqual(contract.decode(wire).operations[0].payload.properties,{"μ🙂":"","source":"μ🙂"*400})
        entries.append({"key":" μ🙂 ","value":"changed"})
        with self.assertRaisesRegex(ValueError,"duplicate normalized keys"):contract.decode(wire)
        kind="replace_component_package";contract=proposal_wire_contract([kind])
        wire=contract.encode(intent(kind,operation_samples()[kind]))
        entries=wire["operations"][0]["payload"]["terminal_map"]
        entries.append({"key":entries[0]["key"].upper(),"value":str(uuid.uuid4())})
        with self.assertRaisesRegex(ValueError,"duplicate normalized keys"):contract.decode(wire)
        entries[-1]["key"]=str(uuid.uuid4());entries[-1]["value"]=entries[0]["value"]
        with self.assertRaisesRegex(ValidationError,"one-to-one"):contract.decode(wire)

    def test_canonical_semantics_are_revalidated_after_wire_shape_validation(self):
        samples=operation_samples()
        for kind,change in [("set_rule",lambda p:p.update(value_nm=0)),
            ("add_graphic",lambda p:p["points"].append({"x":0,"y":1})),
            ("add_zone",lambda p:p.update(net_id={"present":False})),
            ("update_component_properties",lambda p:p.update(value={"present":False},properties={"present":False})),
            ("add_via",lambda p:p.update(drill_nm=p["diameter_nm"]))]:
            with self.subTest(kind=kind):
                contract=proposal_wire_contract([kind]);wire=contract.encode(intent(kind,samples[kind]))
                change(wire["operations"][0]["payload"])
                contract.model.model_validate(wire)
                with self.assertRaises(ValidationError):contract.decode(wire)

    def test_map_entry_bounds_and_omit_only_metadata_are_preserved(self):
        samples=operation_samples();kind="update_component_properties";contract=proposal_wire_contract([kind])
        wire=contract.encode(intent(kind,samples[kind]))
        for values in [[{"key":str(i),"value":"x"} for i in range(65)],[{"key":"bad\nkey","value":"x"}],[{"key":"key","value":"x"*1001}],[{"key":"key","value":"x","authority":True}]]:
            changed=deepcopy(wire);changed["operations"][0]["payload"]["properties"]={"present":True,"value":values}
            with self.assertRaises(ValidationError):contract.decode(changed)
        kind="place_component";contract=proposal_wire_contract([kind]);wire=contract.encode(intent(kind,samples[kind]))
        for name in ["definition_version","footprint_version","terminal_ids"]:
            self.assertEqual(wire["operations"][0]["payload"][name],{"present":False})
            changed=deepcopy(wire);changed["operations"][0]["payload"][name]={"present":True,"value":None}
            with self.assertRaises(ValidationError):contract.decode(changed)

    def test_no_bool_float_precision_or_mutated_model_bypass_and_bounded_transport(self):
        contract=proposal_wire_contract(["move_component"])
        wire=contract.encode(intent("move_component",operation_samples()["move_component"]))
        for invalid in [True,1.5,2**53]:
            changed=deepcopy(wire);changed["operations"][0]["payload"]["position"]["x"]=invalid
            with self.assertRaises(ValidationError):contract.decode(changed)
        model=contract.model.model_validate(wire);model.operations[0].payload.position.x=True
        with self.assertRaises(ValidationError):contract.decode(model)
        with self.assertRaisesRegex(ValueError,"byte budget"):contract.decode({"rationale":"x"*MAX_WIRE_BYTES})
        for field in ["owner_user_id","approval_id","client_request_id","expected_revision_id"]:
            with self.assertRaises(ValidationError):contract.decode({**wire,field:str(uuid.uuid4())})
        for invalid in [float("nan"),float("inf"),object()]:
            with self.assertRaisesRegex(ValueError,"finite typed JSON"):contract.decode({**wire,"rationale":invalid})
