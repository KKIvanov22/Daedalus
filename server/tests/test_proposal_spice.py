import json
import os
import subprocess
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from server.assistant.analysis_store import analysis_input_digest
from server.assistant.proposal_spice import ProposalSpiceComparison
from server.assistant.proposal_spice import (ProposalSpiceRequest, ProposalSpiceJobEvidence,
    ProposalSpicePostCommit, ProposalSpicePairView, ProposalSpicePairsPage, ProposalSpiceRead)
from server.assistant.proposal_store import ProposalSettings
from server.assistant.proposal_tools import GetProposalSpiceArgs
from server.assistant.engineering import ScenarioInput
from server.assistant.spice import SpiceRunInput


class ProposalSpiceContractTests(unittest.TestCase):
    def setUp(self):
        self.board,self.proposal,self.pair,self.scenario,self.base_revision=[uuid.uuid4() for _ in range(5)]
        self.base_sha="a"*64;self.preview_sha="b"*64;self.scenario_sha="c"*64
        self.run=SpiceRunInput(analysis={"kind":"op"})

    def job(self,phase,sha,revision,status="completed"):
        return {"phase":phase,"job_id":str(uuid.uuid4()),"status":status,"error_code":None,"input_sha256":"d"*64,
            "target_snapshot_sha256":sha,"target_revision_id":str(revision) if revision else None,"cache_hit":False,
            "compute_milliseconds":15,"usage_uncertain_seconds":0,"artifact_sha256":"e"*64 if status=="completed" else None,
            "summary":{"analysis":"op","signals":[]}}

    def value(self,baseline_status="completed",proposed_status="completed"):
        return {"schema":"proposal_spice_comparison/1","phase":"preview","pair_id":str(self.pair),"proposal_id":str(self.proposal),
            "payload_sha256":"f"*64,"board_id":str(self.board),"base_revision_id":str(self.base_revision),"base_sha256":self.base_sha,
            "preview_sha256":self.preview_sha,"scenario_id":str(self.scenario),"scenario_sha256":self.scenario_sha,"scenario_name":"Saved circuit",
            "input_provenance":"user_supplied_unverified","run":self.run.model_dump(mode="json"),
            "baseline":self.job("baseline",self.base_sha,self.base_revision,baseline_status),
            "proposed":self.job("proposed",self.preview_sha,None,proposed_status)}

    def test_comparison_requires_actual_terminal_jobs_and_exact_snapshot_phases(self):
        value=ProposalSpiceComparison.verify_pair(self.value())
        self.assertEqual(value.baseline.target_snapshot_sha256,self.base_sha)
        self.assertEqual(value.proposed.target_revision_id,None)
        with self.assertRaises(ValueError):ProposalSpiceComparison.verify_pair(self.value(proposed_status="running"))
        bad=self.value();bad["proposed"]["target_snapshot_sha256"]=self.base_sha
        with self.assertRaises(ValueError):ProposalSpiceComparison.verify_pair(bad)

    def test_saved_analysis_digest_is_unchanged_without_preview_target_and_distinguishes_targets(self):
        scenario=ScenarioInput(name="Simple circuit",components=[{"component_id":uuid.uuid4(),"source_note":"Explicit test fixture"}])
        generated=SimpleNamespace(text="generated netlist")
        standard=analysis_input_digest(self.base_revision,scenario,self.run,generated)
        self.assertEqual(standard,analysis_input_digest(self.base_revision,scenario,self.run,generated))
        baseline=analysis_input_digest(self.base_revision,scenario,self.run,generated,target_snapshot_sha256=self.base_sha,
            target_revision_id=self.base_revision,phase="baseline")
        hypothetical=analysis_input_digest(self.base_revision,scenario,self.run,generated,target_snapshot_sha256=self.preview_sha,
            phase="proposed")
        self.assertNotEqual(standard,baseline)
        self.assertNotEqual(baseline,hypothetical)

    def test_published_spice_schemas_match_the_runtime_contracts(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        contracts={"proposal_spice_request":ProposalSpiceRequest,
            "proposal_spice_job_evidence":ProposalSpiceJobEvidence,
            "proposal_spice_comparison":ProposalSpiceComparison,
            "proposal_spice_post_commit":ProposalSpicePostCommit,
            "proposal_spice_pair":ProposalSpicePairView,
            "proposal_spice_pairs":ProposalSpicePairsPage,
            "proposal_spice_read":ProposalSpiceRead}
        for name,model in contracts.items():
            with self.subTest(schema=name):
                saved=json.loads((root/(name+".schema.json")).read_text(encoding="utf-8"))
                expected={"$schema":"https://json-schema.org/draft/2020-12/schema",
                    "$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema()}
                self.assertEqual(saved,expected)
                self.assertFalse(saved["additionalProperties"])
        read=json.loads((root/"edit_proposal_spice_read.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(read,{"$schema":"https://json-schema.org/draft/2020-12/schema",
            "$id":"https://daedalus.local/schemas/edit_proposal_spice_read/1",**GetProposalSpiceArgs.model_json_schema()})
        self.assertFalse(read["additionalProperties"])

    def test_canonical_preview_service_import_does_not_require_api_jwt_secret(self):
        environment=os.environ.copy()
        environment["JWT_SECRET_KEY"]=""
        subprocess.run([sys.executable,"-c","from server.services.pcb_service import PcbService; assert PcbService"],
            check=True,env=environment,capture_output=True,text=True)

    def test_pair_limit_is_configurable_through_the_documented_environment_setting(self):
        with patch.dict(os.environ,{"ASSISTANT_PROPOSAL_MAX_SPICE_PAIRS_PER_DRAFT":"6"}):
            self.assertEqual(ProposalSettings.from_environment().max_spice_pairs_per_draft,6)
