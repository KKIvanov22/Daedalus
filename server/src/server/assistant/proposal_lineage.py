"""Shared transport invariant for forward edits and protected inverse lineage."""
from typing import Literal
import uuid

from pydantic import ConfigDict, model_validator

from .dcp import DcpModel


class TransactionLineage(DcpModel):
    model_config=ConfigDict(json_schema_extra={"allOf":[{
        "if":{"properties":{"transaction_kind":{"const":"edit"}}},
        "then":{"properties":{"source_transaction_id":{"type":"null"}}},
        "else":{"properties":{"source_transaction_id":{"type":"string","format":"uuid"}}}
    }]})
    transaction_kind: Literal["edit","undo"]
    source_transaction_id: uuid.UUID | None

    @model_validator(mode="after")
    def exact_lineage(self):
        if (self.transaction_kind=="edit")!=(self.source_transaction_id is None):
            raise ValueError("Only undo transactions have a source transaction")
        return self
