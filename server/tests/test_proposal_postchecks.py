import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.proposal_authorization import ApprovalGrant, ApprovePreviewRequest, CommitPreviewRequest, TransactionResult, TransactionPage
from server.assistant.proposal_postchecks import CheckFailure, PostCheckArtifact, PostCheckSettings, run_child
from server.domain.board_changes import content_hash
from server.domain.commands import apply_operations
from server.domain.serialization import to_payload
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation_provenance import validation_engine_fingerprint
from server.assistant.engineering import ScenarioInput, scenario_digest
from server.assistant.proposal_analysis_contracts import AnalysisSource, ProposalAnalysisRequest, PreviewAnalysis, PostCommitAnalysis, ScenarioReference
from server.assistant.proposal_analysis_engine import analysis_engine_fingerprint
from server.assistant.proposal_tools import GetProposalAnalysisArgs


class ProposalPostCheckTests(unittest.TestCase):
    def test_calculation_child_imports_do_not_load_database_provider_or_application_configuration(self):
        code="""
import sys
import server.assistant.proposal_analysis_engine
import server.domain.postcheck_runner
for name in ('server.database', 'server.core.config', 'server.models', 'server.assistant.providers'):
    assert name not in sys.modules, name
"""
        environment={key:value for key,value in os.environ.items() if key.upper() in {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP"}}
        completed=subprocess.run([sys.executable,"-c",code],env=environment,capture_output=True,text=True,timeout=20)
        self.assertEqual(completed.returncode,0,completed.stderr)

    def task(self):
        board=rectangular_two_layer_board("Post-check child QA",20_000_000,20_000_000)
        board=apply_operations(board,[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"set_rule","payload":{"rule":"min_trace_width_nm","value_nm":250_001}}])
        payload=to_payload(board)
        return {"schema":"edit_post_check_input/1","transaction_id":str(uuid.uuid4()),"revision_id":str(uuid.uuid4()),"committed_sha256":content_hash(payload),
            "expected_engine_sha256":validation_engine_fingerprint(),"board":payload,"lease_token":uuid.uuid4(),"attempts":1}

    def test_real_child_executes_checks_without_inheriting_credentials(self):
        import subprocess
        original=subprocess.Popen
        captured={}
        def start(*args,**kwargs):
            captured.update(kwargs["env"])
            return original(*args,**kwargs)
        with patch.dict(os.environ,{"GEMINI_API_KEY":"synthetic-private-key","JWT_SECRET_KEY":"synthetic-private-key","DATABASE_URL":"synthetic-private-url"}),patch("server.assistant.proposal_postchecks.subprocess.Popen",side_effect=start):
            task=self.task()
            text=run_child(task,PostCheckSettings(timeout_seconds=15))
        result=PostCheckArtifact.model_validate_json(text)
        self.assertEqual(str(result.revision_id),task["revision_id"])
        self.assertEqual(result.board_sha256,task["committed_sha256"])
        self.assertEqual(result.revision,2)
        self.assertEqual(result.phase,"post_commit")
        self.assertEqual({item.analysis for item in result.not_run},{"spice","thermal"})
        for key in ["GEMINI_API_KEY","JWT_SECRET_KEY","DATABASE_URL"]:self.assertTrue(key not in captured)
        raw=json.loads(text);raw["is_valid"]=not raw["is_valid"]
        with self.assertRaises(ValidationError):PostCheckArtifact.model_validate(raw)

    def test_changed_engine_or_corrupt_source_never_produce_a_pass(self):
        task=self.task()
        with patch("server.assistant.proposal_postchecks.subprocess.Popen") as process:
            with self.assertRaises(CheckFailure) as error:run_child({**task,"expected_engine_sha256":"0"*64},PostCheckSettings())
            self.assertTrue(error.exception.permanent)
            process.assert_not_called()
        task["board"]["outline"]["vertices"][0]["x"]=True
        with self.assertRaises(CheckFailure):run_child(task,PostCheckSettings(timeout_seconds=15))

    def test_real_child_recalculates_bound_inputs_on_the_saved_revision_and_checks_engine_and_source(self):
        task=self.task();board=rectangular_two_layer_board("Bound calculation child",30_000_000,30_000_000)
        definition=next(value for value in board.component_definitions if value.generic_type=="resistor")
        footprint=next(value for value in board.footprint_definitions if value.name.startswith("resistor_"))
        identifier=uuid.uuid4()
        board=apply_operations(board,[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"place_component","payload":{"component_id":str(identifier),"definition_id":str(definition.id),"footprint_id":str(footprint.id),"reference":"R1","position":{"x":15_000_000,"y":15_000_000}}}])
        task["board"]=to_payload(board);task["committed_sha256"]=content_hash(task["board"])
        inputs=ScenarioInput(name="Explicit post-commit input",components=[{"component_id":identifier,"power":{"model":"resistor","resistance_ohm":100,"current_a":-.2},"thermal":{"ambient_c":20,"theta_ja_c_per_w":10,"conditions":"Unverified explicit child test"},"source_note":"Synthetic child fixture"}])
        source=AnalysisSource(reference={"scenario_id":uuid.uuid4(),"board_id":board.id,"source_revision_id":uuid.uuid4(),"source_revision":1,"author_user_id":uuid.uuid4(),"input_sha256":scenario_digest(inputs),"name":inputs.name},inputs=inputs)
        request=ProposalAnalysisRequest(analysis="thermal",scenario_id=source.reference.scenario_id,target_ids=[identifier])
        task.update(analysis_requests=[request.model_dump(mode="json")],analysis_sources=[source.model_dump(mode="json")],expected_analysis_engine_sha256=analysis_engine_fingerprint())
        result=PostCheckArtifact.model_validate_json(run_child(task,PostCheckSettings(timeout_seconds=15)))
        actual=result.bound_analyses[0]
        self.assertEqual(actual.evaluation.board_sha256,task["committed_sha256"])
        self.assertAlmostEqual(actual.evaluation.results[0].component.dissipation_w,4)
        self.assertAlmostEqual(actual.evaluation.results[0].component.junction_estimate_c,60)
        self.assertEqual(actual.source,source.reference)
        with self.assertRaises(CheckFailure) as error:run_child({**task,"expected_analysis_engine_sha256":"0"*64},PostCheckSettings())
        self.assertEqual(error.exception.code,"analysis_engine_changed")
        task["analysis_sources"][0]["inputs"]["components"][0]["power"]["current_a"]=.3
        with self.assertRaises(CheckFailure):run_child(task,PostCheckSettings(timeout_seconds=15))

    def test_closed_transport_schemas_match_generated_contracts(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        for name,model in [("edit_proposal_approve",ApprovePreviewRequest),("edit_approval",ApprovalGrant),("edit_proposal_commit",CommitPreviewRequest),("edit_transaction",TransactionResult),("edit_transactions",TransactionPage),("edit_post_checks",PostCheckArtifact),
            ("edit_analysis_request",ProposalAnalysisRequest),("edit_analysis_preview",PreviewAnalysis),("edit_analysis_post_commit",PostCommitAnalysis),("edit_analysis_source",ScenarioReference),("edit_analysis_read",GetProposalAnalysisArgs)]:
            schema=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema()})
            Draft202012Validator.check_schema(schema)
            self.assertFalse(schema["additionalProperties"])
