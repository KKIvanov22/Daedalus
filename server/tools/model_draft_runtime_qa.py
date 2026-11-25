"""CLI-only QA admission in the deployed validator runtime; never an HTTP tool.

Only explicit no-inference fixture records are accepted. Input carries scope
IDs, digests and QA commands, never credentials. Real model evaluation remains
separate from these controlled lifecycle tests.
"""
import json
import sys

from fastapi import HTTPException

from server.assistant.dcp import packet
from server.assistant.model_drafts import ModelDraftScope, ModelDraftStore
from server.assistant.proposal_wire import MAX_WIRE_BYTES
from server.assistant.providers import ToolCall
from server.database import SessionLocal


def main():
    raw=sys.stdin.buffer.read(MAX_WIRE_BYTES+16385)
    if len(raw)>MAX_WIRE_BYTES+16384:raise ValueError("QA envelope exceeds its bounded input")
    value=json.loads(raw)
    if set(value)!={"scope","call_id","arguments","operations"}:raise ValueError("Unsupported QA envelope")
    scope=ModelDraftScope.model_validate(value["scope"])
    if scope.model!="verification/no_inference":raise ValueError("Only explicit controlled QA turns are accepted")
    with SessionLocal() as db:
        result=ModelDraftStore(db,scope).create(ToolCall(value["call_id"],"propose_edit",value["arguments"]),value["operations"])
    print(json.dumps(packet(result)))


if __name__=="__main__":
    try:main()
    except Exception as error:
        detail={"error":type(error).__name__}
        if isinstance(error,HTTPException):detail.update(status=error.status_code,detail=error.detail)
        constraint=getattr(getattr(getattr(error,"orig",None),"diag",None),"constraint_name",None)
        if constraint:detail["constraint"]=constraint
        print(json.dumps(detail),file=sys.stderr);raise SystemExit(1)
