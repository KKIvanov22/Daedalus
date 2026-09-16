import unittest
from unittest.mock import Mock
from server.services.pcb_service import PcbService
from server.services.pcb_service import commit_is_structurally_safe
from server.domain.validation import Severity, ValidationCategory, ValidationReport, Violation
import uuid

class PcbServiceTests(unittest.TestCase):
    def test_revisions_are_loaded_newest_first(self):
        db = Mock(); board = Mock(); board.board_id = "board"
        statement_result = Mock(); statement_result.__iter__ = lambda self: iter(["revision-2", "revision-1"])
        db.scalars.return_value = statement_result
        self.assertEqual(PcbService(db).revisions_for_board(board), ["revision-2", "revision-1"])
        db.scalars.assert_called_once()

    def test_project_boards_are_loaded_most_recent_first(self):
        db = Mock(); db.scalars.return_value = iter(["recent", "older"])
        self.assertEqual(PcbService(db).boards_for_project("project"), ["recent", "older"])

    def test_drc_findings_do_not_block_a_revision_commit(self):
        report = ValidationReport(uuid.uuid4(), 1, (Violation("DRC.BASIC", ValidationCategory.DRC, Severity.ERROR, "clearance", "Clearance", ()),))
        self.assertTrue(commit_is_structurally_safe(report))

    def test_structural_errors_block_a_revision_commit(self):
        report = ValidationReport(uuid.uuid4(), 1, (Violation("STRUCTURAL.CONSISTENCY", ValidationCategory.STRUCTURAL, Severity.ERROR, "broken", "Broken", ()),))
        self.assertFalse(commit_is_structurally_safe(report))
