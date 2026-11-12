from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import uuid

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from server.assistant.catalog_config import CatalogSettings, MAX_RECORD_BYTES, WITHDRAWAL_RESERVED_BYTES
from server.assistant.catalog_store import CatalogStore
from server.assistant.document_store import DocumentStore
from server.assistant.spec_models import PartIdentity, SpecRevision
from server.models import ComponentSpecRevision


class CatalogStoreTests(unittest.TestCase):
    def test_locked_board_scope_expires_on_commit_rollback_and_savepoint_changes(self):
        board, user = uuid.uuid4(), uuid.uuid4()
        project = SimpleNamespace(project_id=uuid.uuid4())
        with Session() as db:
            store = CatalogStore(db)
            store.documents.board_project = Mock(return_value=project)
            store._parents = Mock()
            db.begin()
            self.assertIs(store.locked_board(board, user), project)
            self.assertIs(store.locked_board(board, user), project)
            self.assertEqual(store._parents.call_count, 1)
            for end in [db.commit, db.rollback]:
                end(); db.begin()
                store.locked_board(board, user)
            self.assertEqual(store._parents.call_count, 3)
            nested = db.begin_nested()
            store.locked_board(board, user)
            nested.rollback()
            store.locked_board(board, user)
            self.assertEqual(store._parents.call_count, 5)
            self.assertEqual(store.documents.board_project.call_count, 10)
            self.assertEqual(store.documents.board_project.call_args.kwargs, {"lock":True})

    def test_locked_scope_fences_board_moves_without_locking_foreign_projects(self):
        db = Mock()
        DocumentStore(db).board_project(uuid.uuid4(), uuid.uuid4(), lock=True)
        sql = str(db.scalar.call_args.args[0].compile(dialect=postgresql.dialect()))
        self.assertIn("projects.owner_user_id =", sql)
        self.assertIn("pcb_boards.board_id =", sql)
        self.assertIn("FOR UPDATE OF pcb_boards", sql)

    def test_other_board_or_actor_never_inherits_a_locked_scope(self):
        board, user = uuid.uuid4(), uuid.uuid4()
        with Session() as db:
            db.begin(); store = CatalogStore(db)
            store.documents.board_project = Mock(return_value=SimpleNamespace(project_id=uuid.uuid4()))
            store._parents = Mock()
            store.locked_board(board, user)
            store.locked_board(uuid.uuid4(), user)
            self.assertEqual(store._parents.call_count, 2)
            store.documents.board_project.side_effect = HTTPException(404, "Board not found")
            with self.assertRaises(HTTPException):
                store.locked_board(board, uuid.uuid4())
            self.assertIsNone(store._board_scope)

    def test_capacity_counts_both_scopes_in_one_statement_and_preserves_all_limits(self):
        db = Mock(); store = CatalogStore(db, CatalogSettings(user_parts=2, project_parts=1))
        user, project = uuid.uuid4(), uuid.uuid4()
        for counts, new_part, added, scope in [((2, 0, 0, 0), True, 0, "user"), ((1, 0, 1, 0), True, 0, "project"), ((2, store.config.user_storage_bytes, 1, 0), False, 1, "user"), ((1, 0, 1, store.config.project_storage_bytes), False, 1, "project")]:
            db.execute.return_value.one.return_value = counts
            with self.subTest(scope=scope, counts=counts), self.assertRaises(HTTPException) as error:
                store._capacity(user, project, new_part=new_part, added_bytes=added)
            self.assertEqual(error.exception.detail, {"code":"catalog_capacity_exceeded", "scope":scope})
        db.execute.return_value.one.return_value = (2, 0, 1, 0)
        store._capacity(user, project, new_part=False, added_bytes=1)
        sql = str(db.execute.call_args.args[0].compile(dialect=postgresql.dialect()))
        self.assertEqual(sql.count("FILTER (WHERE"), 4)
        self.assertEqual(db.execute.call_count, 5)

    def test_batched_daily_admission_checks_both_caps_before_incrementing_either(self):
        db = Mock(); store = CatalogStore(db, CatalogSettings(user_daily_reviews=1, project_daily_reviews=1))
        user, project = uuid.uuid4(), uuid.uuid4()
        rows = [SimpleNamespace(scope="user", scope_id=user, reviews=0), SimpleNamespace(scope="project", scope_id=project, reviews=1)]
        db.scalars.return_value = rows
        now = datetime.now(timezone.utc)
        with self.assertRaises(HTTPException) as error:
            store._daily(user, project, now)
        self.assertEqual(error.exception.detail, {"code":"catalog_daily_review_limit", "scope":"project"})
        self.assertEqual([row.reviews for row in rows], [0, 1])
        rows[1].reviews = 0
        store._daily(user, project, now)
        self.assertEqual([row.reviews for row in rows], [1, 1])
        self.assertEqual(db.execute.call_count, 2)
        self.assertEqual(db.scalars.call_count, 2)
        sql = str(db.scalars.call_args.args[0].compile(dialect=postgresql.dialect()))
        self.assertIn("FOR UPDATE", sql)
        self.assertIn("ORDER BY CASE", sql)
        db.scalars.return_value = rows[:1]
        rows[0].reviews = 0
        with self.assertRaises(HTTPException) as error:
            store._daily(user, project, now)
        self.assertEqual(error.exception.status_code, 500)
        self.assertEqual(rows[0].reviews, 0)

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
