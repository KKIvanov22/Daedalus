from pathlib import Path
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import uuid

from pydantic import ValidationError
from jsonschema import Draft202012Validator

from server.assistant.analysis_worker_store import AnalysisWorkerStore
from server.assistant.solver_diagnostics import LOG_BYTES, SolverDiagnostic, capture_diagnostic


class SolverDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.net, self.part = str(uuid.uuid4()), str(uuid.uuid4())
        self.circuit = SimpleNamespace(text="Owned native test\n", node_ids={self.net: "n1"}, element_ids={self.part: "v2"})
        self.identity = {"executable_sha256": "a"*64, "engine_sha256": "b"*64, "version_output": "ngspice owned test"}

    def diagnostic(self, log=b"Warning: singular matrix at n1, v2#branch\n"):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path/"stdout.log").write_bytes(log)
            (path/"stderr.log").write_bytes(b"native failure")
            return capture_diagnostic(path, self.circuit, self.identity, 1)

    def test_capture_preserves_real_output_and_canonical_binding_identity(self):
        diagnostic = self.diagnostic()
        self.assertIn("singular matrix", diagnostic.log_tail)
        self.assertFalse(diagnostic.log_truncated)
        self.assertEqual({str(row.id) for row in diagnostic.bindings}, {self.net, self.part})
        self.assertEqual(diagnostic.return_code, 1)
        self.assertEqual(diagnostic.executable_sha256, self.identity["executable_sha256"])
        self.assertEqual(SolverDiagnostic.model_validate(diagnostic.model_dump(mode="json")), diagnostic)

    def test_published_diagnostic_schema_matches_runtime_and_validates_captured_output(self):
        schema = json.loads((Path(__file__).resolve().parents[2]/"docs/assistant/solver_diagnostic.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema, SolverDiagnostic.model_json_schema())
        Draft202012Validator(schema).validate(self.diagnostic().model_dump(mode="json"))

    def test_capture_bounds_utf8_replacement_text_and_never_loads_entire_logs(self):
        diagnostic = self.diagnostic(b"omitted-start"+b"\xff"*40000+b"final marker n1\n")
        self.assertTrue(diagnostic.log_truncated)
        self.assertLessEqual(len(diagnostic.log_tail.encode()), LOG_BYTES)
        self.assertIn("final marker n1", diagnostic.log_tail)
        self.assertNotIn("omitted-start", diagnostic.log_tail)
        self.assertGreater(diagnostic.original_output_bytes, 40000)
        self.assertEqual(len(diagnostic.bindings), 1)
        with self.assertRaises(ValidationError):
            SolverDiagnostic.model_validate({**diagnostic.model_dump(), "log_tail": "\U0001f9ea"*LOG_BYTES})

    def test_symbol_bindings_are_exact_bounded_and_declare_omissions(self):
        self.circuit.node_ids = {str(uuid.uuid4()): f"n{x}" for x in range(70)}
        text = " ".join(self.circuit.node_ids.values()).encode()+b" unrelated-n9999 v9999"
        diagnostic = self.diagnostic(text)
        self.assertEqual(len(diagnostic.bindings), 50)
        self.assertEqual(diagnostic.bindings_omitted, 20)
        self.assertTrue(all(str(row.id) in self.circuit.node_ids for row in diagnostic.bindings))

    def test_missing_output_and_version_truncation_remain_explicit(self):
        self.identity["version_output"] = "\U0001f9ea"*3000
        with TemporaryDirectory() as directory:
            diagnostic = capture_diagnostic(Path(directory), self.circuit, self.identity, None)
        self.assertFalse(diagnostic.log_available)
        self.assertEqual(diagnostic.log_tail, "")
        self.assertEqual(diagnostic.original_output_bytes, 0)
        self.assertTrue(diagnostic.version_truncated)
        self.assertLessEqual(len(diagnostic.version_output.encode()), 2048)

    def store(self, *, status="running", attempt=1, cancelled=False):
        store = object.__new__(AnalysisWorkerStore)
        store.db = Mock()
        store.config = SimpleNamespace(max_attempts=2)
        job = SimpleNamespace(status=status, attempts=attempt, compute_milliseconds=0, cancel_requested=cancelled, input_sha256="c"*64, request={"max_attempts": 2})
        store._lock_job = Mock(return_value=job)
        store._parent_cancelled = Mock(return_value=False)
        store.publish, store._terminal = Mock(), Mock()
        return store, job

    def test_retention_is_atomic_with_failure_and_cannot_cross_attempt_fences(self):
        diagnostic = self.diagnostic().model_dump(mode="json")
        store, job = self.store()
        store.fail(uuid.uuid4(), 1, "solver_failed", compute_ms=7, diagnostic=diagnostic)
        self.assertEqual(job.compute_milliseconds, 7)
        store.publish.assert_called_once_with(job, "solver_diagnostics", {"attempt": 1, "error_code": "solver_failed", "input_sha256": job.input_sha256, "diagnostic": diagnostic})
        store._terminal.assert_called_once_with(job, "failed", "solver_failed")
        store.db.commit.assert_called_once()
        for status, attempt in (("failed", 1), ("completed", 1), ("running", 2)):
            store, job = self.store(status=status, attempt=attempt)
            store.fail(uuid.uuid4(), 1, "solver_failed", diagnostic=diagnostic)
            store.publish.assert_not_called()
            store.db.rollback.assert_called_once()
        store, job = self.store(cancelled=True)
        store.fail(uuid.uuid4(), 1, "solver_failed", diagnostic=diagnostic)
        store.publish.assert_not_called()
        store._terminal.assert_called_once_with(job, "cancelled", "cancelled")
