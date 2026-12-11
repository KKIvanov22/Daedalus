import unittest
import uuid

from pydantic import ValidationError

from server.assistant.proposal_authorization import ApprovalSettings, ApprovePreviewRequest, CommitPreviewRequest, approval_token_for


class ProposalAuthorizationTests(unittest.TestCase):
    def test_approval_requires_explicit_boolean_and_exact_closed_bindings(self):
        body={"client_request_id":str(uuid.uuid4()),"expected_revision_id":str(uuid.uuid4()),"payload_sha256":"a"*64,"checks_sha256":"b"*64,"acknowledge_risks":True}
        ApprovePreviewRequest.model_validate(body)
        for value in [False,1,"true",None]:
            with self.subTest(value=value),self.assertRaises(ValidationError):ApprovePreviewRequest.model_validate({**body,"acknowledge_risks":value})
        for field in ["owner_user_id","approval_token","skip_checks"]:
            with self.assertRaises(ValidationError):ApprovePreviewRequest.model_validate({**body,field:"forbidden"})
        with self.assertRaises(ValidationError):ApprovePreviewRequest.model_validate({key:value for key,value in body.items() if key!="client_request_id"})

    def test_commit_credential_is_redacted_and_not_an_idempotency_field(self):
        body={"client_request_id":str(uuid.uuid4()),"approval_id":str(uuid.uuid4()),"expected_revision_id":str(uuid.uuid4()),"payload_sha256":"a"*64,"approval_token":"Q"*43}
        request=CommitPreviewRequest.model_validate(body)
        self.assertNotIn("Q"*43,repr(request))
        self.assertNotIn("Q"*43,request.model_dump_json())
        self.assertEqual(request.approval_token.get_secret_value(),"Q"*43)
        no_token=CommitPreviewRequest.model_validate({**body,"approval_token":None})
        self.assertEqual(request.model_dump(mode="json",exclude={"approval_token"}),no_token.model_dump(mode="json",exclude={"approval_token"}))
        for token in ["short","Q"*44,"+"*43,123,True]:
            with self.assertRaises(ValidationError):CommitPreviewRequest.model_validate({**body,"approval_token":token})

    def test_approval_limits_are_bounded_and_strict(self):
        for value in [{"minutes":0},{"minutes":61},{"minutes":True},{"user_daily":0},{"project_daily":10001}]:
            with self.assertRaises(ValidationError):ApprovalSettings(**value)

    def test_approval_credentials_are_scoped_and_regenerable(self):
        approval_id=uuid.uuid4()
        token=approval_token_for(approval_id)
        self.assertRegex(token,r"^[A-Za-z0-9_-]{43}$")
        self.assertEqual(approval_token_for(approval_id),token)
        self.assertNotEqual(approval_token_for(uuid.uuid4()),token)
