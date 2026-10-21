import gzip
import hashlib
import unittest

from server.assistant.analysis_artifacts import artifact_summary, artifact_window, decode_artifact, encode_artifact
from server.assistant.spice_raw import SpiceArtifact
from server.assistant.spice_runner import SolverOutcome


class AnalysisArtifactTests(unittest.TestCase):
    def outcome(self, *, ac=False):
        signal = {"entity_type": "net", "id": "net-uid", "label": "OUT", "unit": "V", "real": [0, 5, -3, 0]}
        if ac:
            signal["imaginary"] = [0, 0, 4, 0]
        artifact = SpiceArtifact("ac" if ac else "tran", "ngspice fixture", "frequency" if ac else "time", "Hz" if ac else "s", [1, 2, 3, 4], {"v(n1)": signal}, {"id": "ground-uid", "label": "GND"})
        return SolverOutcome(artifact, {"executable_sha256": "recorded-hash"}, ("Explicit input assumptions",), "Owned fixture log")

    def test_immutable_codec_roundtrip_and_actual_full_sample_window(self):
        outcome = self.outcome()
        compressed, size, sha = encode_artifact(outcome, {"rev": 2}, max_bytes=10000)
        payload = decode_artifact(compressed, sha256=sha, uncompressed_bytes=size, max_bytes=10000)
        self.assertEqual(payload["binding"], {"rev": 2})
        window = artifact_window(payload, selected_signal="net:net-uid:V", start=1, stop=4, max_points=4, representation="real")
        self.assertEqual(window["points"], [[1, 0], [2, 5], [3, -3], [4, 0]])
        self.assertEqual(window["summary"]["max"]["value"], 5)
        self.assertEqual(window["label"], "OUT")
        self.assertEqual(window["circuit_reference"], {"id": "ground-uid", "label": "GND"})
        self.assertEqual(artifact_summary(outcome)["signals"][0]["label"], "OUT")
        self.assertEqual(artifact_summary(outcome)["signals"][0]["summary"]["min"]["value"], -3)

    def test_tampering_decompression_bombs_and_wrong_signal_are_rejected(self):
        compressed, size, sha = encode_artifact(self.outcome(), {}, max_bytes=10000)
        for content, fingerprint, expected in ((compressed+b"x", sha, size), (compressed, "bad", size), (compressed, sha, size-1)):
            with self.assertRaises(ValueError):
                decode_artifact(content, sha256=fingerprint, uncompressed_bytes=expected, max_bytes=10000)
        bomb = gzip.compress(b"x"*1000000)
        with self.assertRaises(ValueError):
            decode_artifact(bomb, sha256=hashlib.sha256(bomb).hexdigest(), uncompressed_bytes=10, max_bytes=10000)
        payload = decode_artifact(compressed, sha256=sha, uncompressed_bytes=size, max_bytes=10000)
        with self.assertRaises(ValueError):
            artifact_window(payload, selected_signal="foreign", start=1, stop=4, max_points=4, representation="real")

    def test_complex_magnitude_and_undefined_phase_are_distinguished(self):
        outcome = self.outcome(ac=True)
        summary = artifact_summary(outcome)
        self.assertEqual(summary["signals"][0]["representation"], "magnitude")
        self.assertEqual(summary["signals"][0]["summary"]["max"]["value"], 5)
        compressed, size, sha = encode_artifact(outcome, {}, max_bytes=10000)
        payload = decode_artifact(compressed, sha256=sha, uncompressed_bytes=size, max_bytes=10000)
        phase = artifact_window(payload, selected_signal="net:net-uid:V", start=1, stop=4, max_points=4, representation="phase_degrees")
        self.assertEqual(phase["undefined_phase_samples"], 2)
        self.assertEqual(phase["undefined_phase_x"], [1, 4])
        self.assertFalse(phase["connect_points"])
        self.assertNotIn("sample_mean", phase["summary"])
