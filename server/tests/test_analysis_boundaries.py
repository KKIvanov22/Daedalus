import io
import unittest
from unittest.mock import Mock

from pydantic import ValidationError
from starlette.requests import ClientDisconnect

from server.api.routers.analyses import ArtifactStreamResponse, WaveformRequest
from server.assistant.analysis_config import AnalysisSettings
from server.assistant.spice_runner import SolverLimits
from server.services.object_storage import ObjectStorageError, S3ObjectStorage


class AnalysisBoundaryTests(unittest.TestCase):
    def storage(self, payload, declared):
        storage = object.__new__(S3ObjectStorage)
        storage.bucket = "owned-test-bucket"
        storage._client = Mock()
        body = io.BytesIO(payload)
        storage._client.get_object.return_value = {"Body": body, "ContentLength": declared}
        return storage, body

    def test_private_object_reads_enforce_both_declared_and_actual_bytes(self):
        for declared in (3, 100):
            storage, body = self.storage(b"oversized", declared)
            with self.assertRaises(ObjectStorageError):
                storage.get(key="owned/key", max_bytes=5)
            self.assertTrue(body.closed)
        storage, body = self.storage(b"data", 4)
        self.assertEqual(storage.get(key="owned/key", max_bytes=5), b"data")
        self.assertTrue(body.closed)

    def test_incomplete_object_read_does_not_masquerade_as_a_valid_object(self):
        storage, body = self.storage(b"cut", 5)
        with self.assertRaises(ObjectStorageError):
            storage.get(key="owned/key", max_bytes=10)
        self.assertTrue(body.closed)

    def test_invalid_limits_and_waveform_windows_are_rejected(self):
        for limits in ({"wall_seconds": 0}, {"cpu_seconds": 121}, {"memory_bytes": 1}, {"file_bytes": True}):
            with self.assertRaises(ValidationError):
                SolverLimits(**limits)
        with self.assertRaises(ValidationError):
            AnalysisSettings(user_daily_seconds=1)
        for values in ({"start": 2, "stop": 1}, {"start": float("nan"), "stop": 1}, {"start": 0, "stop": 1, "max_points": 10001}):
            with self.assertRaises(ValidationError):
                WaveformRequest(signal_id="owned", **values)


class ArtifactStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnected_download_releases_its_artifact_slot(self):
        releases = []
        response = ArtifactStreamResponse(iter([b"owned artifact"]), release=lambda: releases.append(True))

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                raise OSError("Owned test client disconnected")

        with self.assertRaises(ClientDisconnect):
            await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
        self.assertEqual(releases, [True])
