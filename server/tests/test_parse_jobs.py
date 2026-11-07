from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
import uuid

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from server.assistant.document_sources import DocumentError
from server.assistant.parse_job_config import ParseJobSettings
from server.assistant.parse_job_store import CreateParseRequest, ParseJobStore
from server.assistant.parse_pdf_read import read_saved_pdf
from server.models import DatasheetParsedPage


class ParseJobTests(unittest.TestCase):
    def test_selection_and_quotas_are_strict(self):
        for values in [{"user_active_jobs": True}, {"read_seconds": 0}, {"project_storage_bytes": 1024}, {"project_daily_requests": 0}]:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                ParseJobSettings(**values)
        body = {"client_request_id": str(uuid.uuid4()), "pages": [1, 3]}
        for change in [{"pages": [True]}, {"pages": [3, 1]}, {"pdf_sha256": "0"*64}, {"owner_user_id": str(uuid.uuid4())}, {"limits": {}}]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                CreateParseRequest.model_validate({**body, **change})

    def test_page_index_does_not_materialize_source_text(self):
        sql = str(select(DatasheetParsedPage).compile(dialect=postgresql.dialect()))
        self.assertFalse(re.search(r"datasheet_parsed_pages\.text(?:,|\s)", sql))
        self.assertIn("text_sha256", sql)

    def test_stale_completion_does_not_inspect_or_publish_any_result(self):
        db = Mock(); store = ParseJobStore(db)
        store._lock = Mock(return_value=SimpleNamespace(status="cancelled", attempts=1))
        self.assertFalse(store.complete(uuid.uuid4(), 1, None, None))
        db.commit.assert_not_called()
        db.add.assert_not_called()

    def test_cancelled_claim_releases_storage_and_discards_output_atomically(self):
        job = SimpleNamespace(parse_id=uuid.uuid4(), status="running", attempts=1, lease_expires_at=datetime.now(timezone.utc)+timedelta(seconds=10), owner_user_id=uuid.uuid4(), cancel_requested=True, event_sequence=1)
        db = Mock(); store = ParseJobStore(db)
        store._lock, store.owned, store.source = Mock(return_value=job), Mock(), Mock()
        self.assertFalse(store.complete(job.parse_id, 1, None, None))
        self.assertEqual(job.status, "cancelled")
        self.assertEqual(job.reserved_bytes, 0)
        self.assertTrue(all(not isinstance(call.args[0], DatasheetParsedPage) for call in db.add.call_args_list))
        db.commit.assert_called_once()

    def test_controller_and_storage_modules_import_without_auth_configuration(self):
        allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
        env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        env.update(SERVER_LOAD_DOTENV="false", DATABASE_URL="postgresql+psycopg://invalid:invalid@localhost/invalid")
        result = subprocess.run([sys.executable, "-c", "import sys; import server.jobs.parse_worker, server.services.object_storage; assert 'server.core.config' not in sys.modules; print('no-auth-import')"], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertIn(b"no-auth-import", result.stdout)


class ParseInputTests(unittest.IsolatedAsyncioTestCase):
    async def test_staged_pdf_requires_hash_size_and_active_authority(self):
        body = b"%PDF-explicit-byte-integrity-control"
        snapshot = {"key": "projects/qa/document.pdf", "size": len(body), "sha256": hashlib.sha256(body).hexdigest(), "body": body}
        check = AsyncMock()
        self.assertEqual(await read_saved_pdf(snapshot, seconds=1, check=check), body)
        check.assert_awaited_once()
        with self.assertRaises(DocumentError) as raised:
            await read_saved_pdf({**snapshot, "body": b"%PDF-corrupted"}, seconds=1, check=check)
        self.assertEqual(raised.exception.code, "parse_pdf_integrity_failed")


if __name__ == "__main__":
    unittest.main()
