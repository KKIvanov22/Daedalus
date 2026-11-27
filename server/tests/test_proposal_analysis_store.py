from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import uuid

from fastapi import HTTPException

from server.assistant.engineering import ScenarioInput, scenario_digest
from server.assistant.proposal_analysis_contracts import ProposalAnalysisRequest
from server.assistant.proposal_analysis_store import load_analysis_sources


class AnalysisSourceResourceTests(unittest.TestCase):
    def setUp(self):
        self.board,self.owner,self.revision,self.scenario=[uuid.uuid4() for _ in range(4)]
        self.inputs=ScenarioInput(name="Saved source",components=[{"component_id":uuid.uuid4(),"source_note":"Explicit missing operating inputs"}])
        self.row=SimpleNamespace(scenario_id=self.scenario,owner_user_id=self.owner,input_sha256=scenario_digest(self.inputs),inputs=self.inputs.model_dump(mode="json"))
        self.request=ProposalAnalysisRequest(analysis="thermal",scenario_id=self.scenario,target_ids=[uuid.uuid4()])
        self.db=MagicMock();self.rows=MagicMock();self.db.execute.return_value=self.rows
        self.rows.__iter__.side_effect=lambda:iter([(self.row,1)])

    def load(self):
        return load_analysis_sources(self.db,self.board,self.owner,self.revision,[self.request])

    def test_stream_closes_after_valid_source_and_preserves_exact_input_hash(self):
        source=self.load()[0]
        self.assertEqual(source.reference.input_sha256,scenario_digest(self.inputs))
        self.assertEqual(source.reference.source_revision_id,self.revision)
        self.rows.close.assert_called_once()

    def test_stream_closes_on_source_integrity_and_aggregate_input_budget_failure(self):
        self.row.input_sha256="0"*64
        with self.assertRaises(HTTPException) as error:self.load()
        self.assertEqual(error.exception.status_code,409)
        self.rows.close.assert_called_once();self.rows.close.reset_mock()
        self.row.input_sha256=scenario_digest(self.inputs)
        with patch("server.assistant.proposal_analysis_store.MAX_SOURCE_BYTES",1),self.assertRaises(HTTPException) as error:self.load()
        self.assertEqual(error.exception.status_code,413)
        self.rows.close.assert_called_once()

    def test_missing_exact_revision_source_closes_stream_without_substituting_inputs(self):
        self.rows.__iter__.side_effect=lambda:iter([])
        with self.assertRaises(HTTPException) as error:self.load()
        self.assertEqual(error.exception.status_code,404)
        self.rows.close.assert_called_once()
