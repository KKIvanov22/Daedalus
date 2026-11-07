from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import uuid

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from server.assistant.catalog_config import CatalogSettings, MAX_RECORD_BYTES, WITHDRAWAL_RESERVED_BYTES
from server.assistant.catalog_store import CatalogStore
from server.assistant.spec_models import PartIdentity, SpecRevision
from server.models import ComponentSpecRevision


class CatalogStoreTests(unittest.TestCase):
    def test_admission_settings_are_strict_and_reserve_a_future_withdrawal(self):
        for values in [{"user_parts": True}, {"part_reviews": 0}, {"user_daily_reviews": 0}, {"record_bytes": MAX_RECORD_BYTES+1}, {"user_storage_bytes": MAX_RECORD_BYTES+WITHDRAWAL_RESERVED_BYTES-1}]:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                CatalogSettings(**values)
        CatalogSettings(record_bytes=4096, user_storage_bytes=4096+WITHDRAWAL_RESERVED_BYTES)

    def test_worst_case_unicode_withdrawal_fits_the_immutable_reserved_budget(self):
        record = SpecRevision(**{"schema": "component_spec/1", "revision_id": uuid.uuid4(), "part_id": uuid.uuid4(), "project_id": uuid.uuid4(), "reviewed_by_user_id": uuid.uuid4(),
            "created_at": datetime.now(timezone.utc), "version": 2*CatalogSettings.model_json_schema()["properties"]["part_reviews"]["maximum"],
            "previous_revision_id": uuid.uuid4(), "previous_sha256": "f"*64, "identity": PartIdentity(manufacturer="\U0001f9ea"*160, mpn="\U0001f9ea"*128, package="\U0001f9ea"*128),
            "state": "withdrawn", "review": None, "withdrawal_reason": "\U0001f9ea"*4000})
        size = len(record.model_dump_json(by_alias=True).encode())
        self.assertGreater(size, 16000)
        self.assertLessEqual(size, WITHDRAWAL_RESERVED_BYTES)

    def test_revision_metadata_queries_do_not_materialize_canonical_source_records(self):
        sql = str(select(ComponentSpecRevision).compile(dialect=postgresql.dialect()))
        self.assertNotIn("component_spec_revisions.record_json", sql)
        self.assertIn("record_sha256", sql)

    def test_corrupt_saved_records_fail_closed_without_disclosing_source_contents(self):
        raw = '{"private":"SOURCE_PRIVATE_QA"}'
        store = CatalogStore(Mock())
        store.revision = Mock(return_value=(object(), SimpleNamespace(record_json=raw, record_bytes=len(raw), record_sha256="0"*64)))
        with self.assertRaises(HTTPException) as caught:
            store.record(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
        self.assertEqual(caught.exception.status_code, 500)
        self.assertEqual(caught.exception.detail, "Saved specification record failed integrity checks")
        self.assertNotIn("SOURCE_PRIVATE_QA", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
