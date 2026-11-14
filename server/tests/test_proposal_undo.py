from dataclasses import replace
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import uuid

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.proposal_artifacts import validate_prepared, validate_undo_operation
from server.assistant.proposal_undo import UndoProposalRequest, checked_undo, source_journal
from server.assistant.proposal_lineage import TransactionLineage
from server.domain.board_changes import canonical_json
from server.domain.commands import apply_operations
from server.domain.inverse_transactions import make_inverse
from server.domain.templates import rectangular_two_layer_board


class UndoProposalTests(unittest.TestCase):
    def fixture(self):
        base=rectangular_two_layer_board("Exact undo",20_000_000,20_000_000)
        committed=apply_operations(base,[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"set_rule","payload":{"rule":"min_clearance_nm","value_nm":0}}])
        journal=make_inverse(base,committed)
        text=canonical_json(journal.model_dump(mode="json"))
        source=SimpleNamespace(board_id=base.id,project_id=uuid.uuid4(),transaction_id=uuid.uuid4(),committed_revision=committed.revision,
            committed_revision_id=uuid.uuid4(),inverse_json=text,inverse_sha256=hashlib.sha256(text.encode()).hexdigest(),inverse_bytes=len(text.encode()))
        store=Mock();store.db.scalar.return_value=source
        row=SimpleNamespace(source_transaction_id=source.transaction_id,owner_user_id=uuid.uuid4(),board_id=base.id,
            project_id=source.project_id,base_revision_id=source.committed_revision_id)
        artifact={"source_inverse_sha256":source.inverse_sha256,"prepared_operations":[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"apply_inverse","payload":journal.model_dump(mode="json")}]}
        return base,committed,source,store,row,artifact

    def test_private_inverse_is_exact_and_never_a_public_edit_operation(self):
        base,committed,source,store,row,artifact=self.fixture()
        operations,restored=checked_undo(store,row,artifact,committed)
        self.assertEqual(restored,replace(base,revision=3))
        self.assertEqual(operations,artifact["prepared_operations"])
        with self.assertRaises(ValueError):validate_prepared(operations)
        for malformed in [[],operations*2,[{**operations[0],"operation_version":True}],[{**operations[0],"approved":True}]]:
            with self.assertRaises(ValueError):validate_undo_operation(malformed)

    def test_integrity_scope_and_preconditions_are_enforced(self):
        base,committed,source,store,row,artifact=self.fixture()
        for field,value in [("inverse_bytes",0),("inverse_sha256","0"*64),("board_id",uuid.uuid4()),("committed_revision",5)]:
            original=getattr(source,field);setattr(source,field,value)
            with self.assertRaises(HTTPException) as error:source_journal(store,source.transaction_id,row.owner_user_id)
            self.assertEqual(error.exception.status_code,500)
            setattr(source,field,original)
        row.base_revision_id=uuid.uuid4()
        with self.assertRaises(HTTPException) as error:checked_undo(store,row,artifact,committed)
        self.assertEqual(error.exception.status_code,409)
        row.base_revision_id=source.committed_revision_id
        changed=copy.deepcopy(artifact);changed["prepared_operations"][0]["payload"]["restored_sha256"]="0"*64
        with self.assertRaises(HTTPException) as error:checked_undo(store,row,changed,committed)
        self.assertEqual(error.exception.status_code,500)
        with self.assertRaises(ValueError):checked_undo(store,row,artifact,replace(committed,revision=3))
        store.db.scalar.return_value=None
        with self.assertRaises(HTTPException) as error:source_journal(store,source.transaction_id,row.owner_user_id)
        self.assertEqual(error.exception.status_code,404)

    def test_request_is_closed_bounded_and_matches_published_schema(self):
        body={"client_request_id":str(uuid.uuid4()),"expected_revision_id":str(uuid.uuid4()),"inverse_sha256":"a"*64,
            "rationale":"Undo this exact transaction","expected_benefit":"Restore its preimage","risks":["No simulation executed"]}
        UndoProposalRequest.model_validate(body)
        for field in ["operations","owner_user_id","approved","source_transaction_id"]:
            with self.assertRaises(ValidationError):UndoProposalRequest.model_validate({**body,field:[]})
        schema=json.loads((Path(__file__).resolve().parents[2]/"docs/assistant/edit_undo_proposal.schema.json").read_text())
        self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://daedalus.local/schemas/edit_undo_proposal/1",**UndoProposalRequest.model_json_schema()})
        Draft202012Validator(schema).validate(body)
        lineage_schema=TransactionLineage.model_json_schema()
        for kind,source in [("edit",None),("undo",str(uuid.uuid4()))]:
            valid={"transaction_kind":kind,"source_transaction_id":source}
            TransactionLineage.model_validate(valid)
            Draft202012Validator(lineage_schema).validate(valid)
            invalid={**valid,"source_transaction_id":str(uuid.uuid4()) if source is None else None}
            with self.assertRaises(ValidationError):TransactionLineage.model_validate(invalid)
            self.assertFalse(Draft202012Validator(lineage_schema).is_valid(invalid))
