"""Reproducible typed proposal-input schemas; semantic checks remain required."""
import json
from pathlib import Path

from server.assistant.proposal_operations import OPERATION, CreateProposalRequest, ProposalIntent
from server.assistant.proposal_store import DismissPreviewRequest, ProposalPage, ProposalReceipt
from server.domain.inverse_transactions import InverseTransaction


def main():
    root=Path(__file__).resolve().parents[2]/"docs/assistant"
    for name, schema in [("edit_proposal_operation",OPERATION.json_schema()),("edit_proposal_intent",ProposalIntent.model_json_schema()),("edit_proposal_create",CreateProposalRequest.model_json_schema()),("edit_proposal_receipt",ProposalReceipt.model_json_schema()),("edit_proposals",ProposalPage.model_json_schema()),("edit_proposal_dismiss",DismissPreviewRequest.model_json_schema()),("board_inverse",InverseTransaction.model_json_schema())]:
        value={"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**schema}
        (root/(name+".schema.json")).write_text(json.dumps(value,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
