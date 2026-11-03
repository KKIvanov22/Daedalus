from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from server.assistant.document_config import DocumentSettings, configured_sources
from server.assistant.document_sources import DocumentError
from server.assistant.document_store import CreateDocumentRequest, DocumentStore
from server.api.routers.documents import read_document_bytes
from server.models import DatasheetJob
from server.services.document_archive_service import DocumentArchiveService
from server.services.object_storage import ObjectStorageError


class DocumentJobTests(unittest.TestCase):
    def test_registry_is_explicit_bounded_and_has_no_implicit_vendor(self):
        with patch.dict(os.environ, {"ASSISTANT_DOCUMENT_SOURCES_JSON": "[]"}):
            self.assertEqual(configured_sources(), {})
        value = {"source_id": "publisher", "label": "Publisher", "origins": [{"host": "docs.example.com", "path_prefixes": ["/ds/"]}]}
        with patch.dict(os.environ, {"ASSISTANT_DOCUMENT_SOURCES_JSON": json.dumps([value])}):
            self.assertEqual(list(configured_sources()), ["publisher"])
        for raw in [json.dumps([value, value]), "{}", " "*65537, json.dumps([value]*33)]:
            with patch("server.assistant.document_config.os.environ", {"ASSISTANT_DOCUMENT_SOURCES_JSON": raw}), self.assertRaises(ValueError):
                configured_sources()

    def test_request_and_capacity_settings_are_strict(self):
        for values in [{"user_active_jobs": True}, {"project_daily_requests": 0}, {"project_storage_bytes": 1024}, {"download_concurrency": 17}]:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                DocumentSettings(**values)
        body = {"client_request_id": str(uuid.uuid4()), "source_id": "publisher", "url": "https://docs.example.com/ds/a.pdf"}
        for changes in [{"source_snapshot": {}}, {"url": "x"*2049}, {"source_id": "*"}, {"client_request_id": "bad"}]:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                CreateDocumentRequest.model_validate({**body, **changes})

    def test_history_and_claim_queries_do_not_materialize_private_pdf_bytes(self):
        sql = str(select(DatasheetJob).compile(dialect=postgresql.dialect()))
        self.assertNotIn("pending_payload", sql)
        self.assertIn("source_policy_sha256", sql)

    def test_stale_completion_and_control_are_fenced_before_accessing_any_output(self):
        db = Mock()
        store = DocumentStore(db, sources={})
        store._lock = Mock(return_value=SimpleNamespace(status="cancelled", attempts=1))
        self.assertFalse(store.complete(uuid.uuid4(), 1, None))
        db.commit.assert_not_called()
        db.scalar.return_value = SimpleNamespace(status="running", attempts=2)
        with self.assertRaises(DocumentError) as raised:
            store.control(uuid.uuid4(), 1)
        self.assertEqual(raised.exception.code, "document_attempt_superseded")

    def test_cancellation_before_completion_discards_bytes_and_releases_reservation(self):
        job = SimpleNamespace(status="running", attempts=1, lease_expires_at=datetime.now(timezone.utc)+timedelta(seconds=10), owner_user_id=uuid.uuid4(), cancel_requested=True, event_sequence=2, document_id=uuid.uuid4())
        db = Mock(); store = DocumentStore(db, sources={})
        store._lock, store.owned = Mock(return_value=job), Mock(return_value=job)
        self.assertFalse(store.complete(job.document_id, 1, None))
        self.assertEqual(job.status, "cancelled")
        self.assertEqual(job.reserved_bytes, 0)
        self.assertFalse(hasattr(job, "pending_payload"))
        db.commit.assert_called_once()

    def test_storage_outage_keeps_exact_staged_bytes_and_retry_clears_only_after_success(self):
        payload = b"%PDF-1.7\nOwned outbox test"
        job = SimpleNamespace(document_id=uuid.uuid4(), object_key="projects/owned/datasheets/test.pdf", pending_payload=payload, sha256=hashlib.sha256(payload).hexdigest(), size_bytes=len(payload), archive_attempts=0)
        db, storage = Mock(), Mock()
        db.scalar.side_effect = [job, job]
        storage.put.side_effect = ObjectStorageError("No remote body retained")
        self.assertEqual(DocumentArchiveService(db).process_batch(storage, limit=1), 1)
        self.assertEqual(job.storage_status, "failed")
        self.assertEqual(job.storage_error, "document_storage_unavailable")
        self.assertEqual(job.pending_payload, payload)
        db.scalar.side_effect = [job, job]; storage.put.side_effect = None
        self.assertEqual(DocumentArchiveService(db).process_batch(storage, limit=1), 1)
        self.assertIsNone(job.pending_payload)
        self.assertEqual(job.storage_status, "uploaded")

    def test_corrupt_private_object_is_not_downloaded_or_reported_as_valid(self):
        db, storage = Mock(), Mock()
        storage.get.return_value = b"%PDF-corrupt"
        job = SimpleNamespace(status="completed", storage_error=None, document_id=uuid.uuid4(), sha256="0"*64, size_bytes=12, object_key="private-key", pending_payload=None)
        with self.assertRaises(HTTPException) as raised:
            read_document_bytes(db, job, storage)
        self.assertEqual(raised.exception.status_code, 409)
        db.commit.assert_called_once()

    def test_worker_imports_without_inference_signing_or_storage_configuration(self):
        allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
        environment = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        environment.update(DATABASE_URL="postgresql+psycopg://invalid:invalid@localhost/invalid", SERVER_LOAD_DOTENV="false")
        result = subprocess.run([sys.executable, "-c", "import server.jobs.document_worker; print('document-controller-imported')"], cwd=Path(__file__).resolve().parents[1], env=environment, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertIn(b"document-controller-imported", result.stdout)


if __name__ == "__main__":
    unittest.main()
