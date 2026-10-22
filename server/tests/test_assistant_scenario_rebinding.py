from copy import deepcopy
from dataclasses import replace
import unittest
import uuid
import time
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from pydantic import ValidationError
from fastapi import HTTPException
from itsdangerous import URLSafeTimedSerializer

from server.api.routers.assistant import RebindConfirmRequest
from server.assistant.engineering import ScenarioInput, scenario_digest
from server.assistant.scenario_rebinding import review_changes, confirm, HistoryCursor, REVIEW_VERSION
from server.domain.board import Trace, Layer, LayerKind
from server.domain.geometry import Point2D, LineSegment
from test_assistant_spice import circuit_fixture


class ScenarioRebindingTests(unittest.TestCase):
    def test_history_keyset_preserves_timestamp_and_rejects_cross_query_tokens(self):
        codec = HistoryCursor("test-secret")
        created, uid = datetime.now(timezone.utc), uuid.uuid4()
        binding = {"board_id": "owned", "scenario_id": "saved", "rev": 4}
        token = codec.next(created, uid, binding)
        self.assertEqual(codec.read(token, binding), (created, uid))
        for query in ({**binding, "board_id": "other"}, {**binding, "scenario_id": "other"}, {**binding, "rev": 5}):
            with self.assertRaises(ValueError):
                codec.read(token, query)
        with self.assertRaises(ValueError):
            codec.read(token+"tamper", binding)

    def setUp(self):
        self.before, inputs = circuit_fixture()
        self.inputs = ScenarioInput(name="Reviewed explicit circuit", spice=inputs)
        self.after = deepcopy(self.before)
        self.after.revision += 1

    def test_revision_only_does_not_invent_changes_or_mutate_assumptions(self):
        original = scenario_digest(self.inputs)
        changes, issues = review_changes(self.before, self.after, self.inputs)
        self.assertEqual(changes, [])
        self.assertEqual(issues, [])
        self.assertEqual(scenario_digest(self.inputs), original)

    def test_movement_and_external_board_changes_are_visible(self):
        self.after.components[1] = replace(self.after.components[1], position=Point2D(20000000, 30000000), rotation_degrees=90)
        changes, issues = review_changes(self.before, self.after, self.inputs)
        moved = next(row for row in changes if row["field"] == "placement_nm")
        self.assertEqual(moved["after"]["position"], {"x": 20000000, "y": 30000000})
        self.assertTrue(any(row["entity_type"] == "board" and row["field"] == "components" for row in changes))
        self.assertEqual(issues, [])

    def test_actual_logical_pin_mapping_is_compared_and_missing_identity_blocks_reuse(self):
        terminal = self.after.terminals[0]
        alternative = self.after.nets[1].id if terminal.net_id != self.after.nets[1].id else self.after.nets[0].id
        self.after.terminals[0] = replace(terminal, net_id=alternative)
        changes, issues = review_changes(self.before, self.after, self.inputs)
        pin = next(row for row in changes if row["field"] == "model_pin_nets")
        self.assertNotEqual(pin["before"], pin["after"])
        self.assertTrue(issues)
        self.after.components = self.after.components[1:]
        changes, issues = review_changes(self.before, self.after, self.inputs)
        self.assertTrue(any(row["field"] == "identity" and row["after"] is None for row in changes))
        self.assertTrue(issues)

    def test_whole_board_new_fitted_device_blocks_copy_without_guessing_exclusion(self):
        self.after.components.append(replace(self.after.components[1], id=uuid.uuid4(), reference="Rnew"))
        changes, issues = review_changes(self.before, self.after, self.inputs)
        self.assertTrue(any(row["label"] == "Rnew" and row["field"] == "identity" for row in changes))
        self.assertTrue(issues)
        self.assertEqual(len(self.inputs.spice.excluded_devices), 1)

    def test_calculator_trace_geometry_and_stackup_are_compared_in_canonical_units(self):
        layer = Layer(uuid.uuid4(), 0, "Top", LayerKind.COPPER_SIGNAL, copper_thickness_nm=35000)
        trace = Trace(uuid.uuid4(), self.before.nets[0].id, layer.id, 500000, (LineSegment(Point2D(0, 0), Point2D(30000000, 40000000)),))
        for board in (self.before, self.after):
            board.layers.append(layer)
            board.traces.append(trace)
        self.after.traces[0] = replace(trace, width_nm=250000)
        self.after.layers[-1] = replace(layer, copper_thickness_nm=70000)
        inputs = ScenarioInput(name="Explicit conductor", traces=[{"trace_id": trace.id, "current_a": 0, "resistivity_ohm_m": 1.7e-8, "conductor_temperature_c": 20, "source_note": "Test material assumptions"}])
        changes, issues = review_changes(self.before, self.after, inputs)
        changed = next(row for row in changes if row["entity_type"] == "trace")
        self.assertEqual(changed["before"]["length_nm"], 50000000)
        self.assertEqual(changed["after"]["width_nm"], 250000)
        self.assertTrue(any(row["field"] == "layers" for row in changes))
        self.assertEqual(issues, [])

    def test_acknowledgement_requires_an_actual_true_boolean(self):
        for value in (False, 1, "true", None):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                RebindConfirmRequest(expected_rev=2, review_token="signed", acknowledge=value)
        self.assertTrue(RebindConfirmRequest(expected_rev=2, review_token="signed", acknowledge=True).acknowledge)

    def test_expired_review_cannot_reach_the_write_transaction(self):
        db = Mock()
        signed = URLSafeTimedSerializer("test-secret", salt=REVIEW_VERSION).dumps({"review": "expired"})
        with patch("server.assistant.scenario_rebinding.PcbService") as service, patch("server.assistant.scenario_rebinding.context") as read_context:
            service.return_value.board_for_owner.return_value = object()
            with patch("itsdangerous.timed.time.time", return_value=time.time()+901), self.assertRaises(HTTPException) as error:
                confirm(db, uuid.uuid4(), uuid.uuid4(), 2, uuid.uuid4(), signed, "test-secret")
            self.assertEqual(error.exception.status_code, 409)
            read_context.assert_not_called()
            db.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
