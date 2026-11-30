"""Reproducible typed proposal-input schemas; semantic checks remain required."""
import json
from pathlib import Path

from server.assistant.proposal_operations import OPERATION, CreateProposalRequest, ProposalIntent
from server.assistant.proposal_store import DismissPreviewRequest, ProposalPage, ProposalReceipt
from server.domain.inverse_transactions import InverseTransaction
from server.assistant.proposal_authorization import ApprovePreviewRequest, ApprovalGrant, CommitPreviewRequest, TransactionResult, TransactionPage
from server.assistant.proposal_postchecks import PostCheckArtifact
from server.assistant.proposal_undo import UndoProposalRequest
from server.assistant.edit_targets import ListEditTargetsArgs, GetEditTargetArgs, EditTargetsPage, EditTargetPage
from server.assistant.proposal_wire import proposal_wire_contract
from server.assistant.proposal_operations import OPERATION_PAYLOADS
from server.assistant.proposal_sources import ModelDraftSource
from server.assistant.proposal_tools import SelectEditOperationsArgs
from server.assistant.proposal_tools import GetProposalAnalysisArgs, GetProposalSpiceArgs
from server.assistant.proposal_analysis_contracts import ProposalAnalysisRequest, PreviewAnalysis, PostCommitAnalysis, ScenarioReference
from server.assistant.proposal_spice import (ProposalSpiceRequest, ProposalSpiceJobEvidence,
    ProposalSpiceComparison, ProposalSpicePostCommit, ProposalSpicePairView, ProposalSpicePairsPage, ProposalSpiceRead)


def main():
    root=Path(__file__).resolve().parents[2]/"docs/assistant"
    schemas=[("edit_proposal_operation",OPERATION.json_schema()),("edit_proposal_intent",ProposalIntent.model_json_schema()),("edit_proposal_create",CreateProposalRequest.model_json_schema()),("edit_proposal_receipt",ProposalReceipt.model_json_schema()),("edit_proposals",ProposalPage.model_json_schema()),("edit_proposal_dismiss",DismissPreviewRequest.model_json_schema()),("board_inverse",InverseTransaction.model_json_schema()),("edit_proposal_approve",ApprovePreviewRequest.model_json_schema()),("edit_approval",ApprovalGrant.model_json_schema()),("edit_proposal_commit",CommitPreviewRequest.model_json_schema()),("edit_transaction",TransactionResult.model_json_schema()),("edit_transactions",TransactionPage.model_json_schema()),("edit_post_checks",PostCheckArtifact.model_json_schema()),("edit_undo_proposal",UndoProposalRequest.model_json_schema())]
    schemas.extend((name,model.model_json_schema()) for name,model in [("edit_targets_request",ListEditTargetsArgs),("edit_target_request",GetEditTargetArgs),("edit_targets",EditTargetsPage),("edit_target",EditTargetPage)])
    schemas.append(("edit_proposal_model_intent",proposal_wire_contract(list(OPERATION_PAYLOADS)).model.model_json_schema()))
    schemas.append(("edit_model_source",ModelDraftSource.model_json_schema()))
    schemas.append(("edit_operation_selection",SelectEditOperationsArgs.model_json_schema()))
    schemas.extend((name,model.model_json_schema()) for name,model in [("edit_analysis_request",ProposalAnalysisRequest),("edit_analysis_preview",PreviewAnalysis),("edit_analysis_post_commit",PostCommitAnalysis),("edit_analysis_source",ScenarioReference),("edit_analysis_read",GetProposalAnalysisArgs)])
    schemas.extend((name,model.model_json_schema()) for name,model in [
        ("proposal_spice_request",ProposalSpiceRequest),
        ("proposal_spice_job_evidence",ProposalSpiceJobEvidence),
        ("proposal_spice_comparison",ProposalSpiceComparison),
        ("proposal_spice_post_commit",ProposalSpicePostCommit),
        ("proposal_spice_pair",ProposalSpicePairView),
        ("proposal_spice_pairs",ProposalSpicePairsPage),
        ("proposal_spice_read",ProposalSpiceRead),
    ])
    schemas.append(("edit_proposal_spice_read",GetProposalSpiceArgs.model_json_schema()))
    for name,schema in schemas:
        value={"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**schema}
        (root/(name+".schema.json")).write_text(json.dumps(value,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
