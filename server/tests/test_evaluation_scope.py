import json
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from pydantic import ValidationError
from jsonschema import Draft202012Validator

from server.assistant.evaluation_scope import ScopeStudy, distribution, fixture, measure_world, wire
from server.domain.serialization import to_payload


class ScopeStudyTests(unittest.TestCase):
    def test_frozen_manifest_has_a_valid_closed_companion_schema(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        schema=json.loads((root/"scope_benchmark_manifest.schema.json").read_bytes())
        self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://daedalus.local/schemas/assistant_scope_study/1",**ScopeStudy.model_json_schema()})
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(json.loads((root/"scope_benchmark.manifest.json").read_bytes()))
        self.assertFalse(schema["additionalProperties"])

    def study(self):
        value=json.loads((Path(__file__).resolve().parents[2]/"docs/assistant/scope_benchmark.manifest.json").read_bytes())
        return ScopeStudy.model_validate({**value,"components":32,"cold_repeats":1,"warm_repeats":2,"graph_nodes":10,"membership_page_size":7})

    def test_fixtures_are_seed_reproducible_with_exact_canonical_ids_and_units(self):
        board,selected,target=fixture(32,103,"shared_return")
        duplicate,selected_again,target_again=fixture(32,103,"shared_return")
        self.assertEqual(wire(to_payload(board)),wire(to_payload(duplicate)))
        self.assertEqual((selected,target),(selected_again,target_again))
        self.assertNotEqual(board.id,fixture(32,211,"shared_return")[0].id)
        self.assertEqual(len(board.terminals),64)
        self.assertEqual(board.layers[0].copper_thickness_nm,35000)

    def test_local_and_high_fanout_worlds_preserve_scope_and_complete_signed_pages(self):
        for topology in ["local_islands","shared_return"]:
            payloads={};result=measure_world(self.study(),103,topology,capture=lambda key,value:payloads.__setitem__(key,value))
            self.assertTrue(all(result["correctness"].values()),result["correctness"])
            self.assertEqual(result["membership"]["members"],4 if topology=="local_islands" else 32)
            self.assertEqual(result["membership"]["pages"],1 if topology=="local_islands" else 5)
            self.assertEqual(set(payloads),{"L0","L1","L2_membership","whole_board"})
            self.assertEqual(len(result["warm_context"]["L0"]["samples_ms"]),2)
            self.assertLess(result["context_bytes"]["L0"],result["whole_board_bytes"])

    def test_partitions_are_disjoint_closed_bounded_and_failures_are_not_threshold_changes(self):
        value=self.study().model_dump(mode="json",by_alias=True)
        for fields in [{"audit_seeds":value["development_seeds"]},{"components":31},{"warm_repeats":True},{"topologies":["local_islands","local_islands"]},{"unknown":True}]:
            with self.assertRaises(ValidationError):ScopeStudy.model_validate({**value,**fields})
        value["gates"]["l0_max_bytes"]=1
        result=measure_world(ScopeStudy.model_validate(value),103,"local_islands")
        self.assertFalse(result["gates"]["l0_payload"]);self.assertFalse(result["passed"])
        self.assertEqual(value["gates"]["l0_max_bytes"],1)

    def test_p95_uses_actual_nearest_rank_samples_and_refuses_missing_measurements(self):
        self.assertEqual(distribution(list(range(1,21)))["p95_ms"],19)
        with self.assertRaises(ValueError):distribution([])

    def test_small_shared_return_is_complete_when_the_declared_scope_fits(self):
        study=self.study().model_copy(update={"components":4})
        result=measure_world(study,103,"shared_return")
        self.assertTrue(all(result["correctness"].values()),result["correctness"])
        self.assertEqual(result["membership"]["members"],4)

    def test_cli_freezes_exact_sources_and_refuses_overwriting_a_retained_study(self):
        root=Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as directory:
            manifest=Path(directory)/"manifest.json";output=Path(directory)/"report.json"
            manifest.write_bytes(wire(self.study().model_dump(mode="json",by_alias=True)))
            command=[sys.executable,str(root/"server/tools/benchmark_assistant_scope.py"),"--partition","development","--manifest",str(manifest),"--output",str(output)]
            environment={key:value for key,value in os.environ.items() if key.upper() in {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP"}}
            first=subprocess.run(command,env=environment,capture_output=True,text=True,timeout=20)
            self.assertEqual(first.returncode,0,first.stderr)
            result=json.loads(output.read_bytes());snapshot=output.with_suffix(".sources.zip")
            self.assertTrue(result["native_gates_passed"]);self.assertEqual(result["world_records"],6)
            self.assertEqual(result["seed_clusters"],3);self.assertFalse(result["inference_used"])
            self.assertFalse(result["all_content_tokens_measured"])
            with zipfile.ZipFile(snapshot) as archive:
                for name,sha in result["source_sha256"].items():self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(),sha)
            before=(output.read_bytes(),snapshot.read_bytes())
            second=subprocess.run(command,env=environment,capture_output=True,text=True,timeout=20)
            self.assertNotEqual(second.returncode,0)
            self.assertEqual((output.read_bytes(),snapshot.read_bytes()),before)
