"""Selected proposal contracts and a draft-only admitted-worker bridge."""
import asyncio
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, ValidationError, field_validator

from .dcp import DcpModel, ToolResult
from .model_drafts import ModelDraftScope, ModelDraftStore
from .proposal_operations import OPERATION_PAYLOADS


class SelectEditOperationsArgs(DcpModel):
    operations: Annotated[list[Literal[tuple(OPERATION_PAYLOADS)]],Field(min_length=1,max_length=len(OPERATION_PAYLOADS),json_schema_extra={"uniqueItems":True})]

    @field_validator("operations")
    @classmethod
    def distinct(cls,value):
        if len(set(value))!=len(value):raise ValueError("Select each operation once")
        return value


SELECT_OPERATIONS_DESCRIPTION=(
    "Select canonical operation kinds for the next step's propose_edit contract; call this alone. "
    "Choose only the kinds needed, including multiple kinds for one atomic mixed edit. "
    "Selection creates no draft and supplies no engineering evidence. Read exact saved target fields before preparing changes."
)
PROPOSE_EDIT_DESCRIPTION=(
    "Create one immutable unapproved edit draft against this turn's saved revision. "
    "Use only exact saved UUIDs and canonical integer nanometres, never rounded context coordinates. "
    "Optional fields use {present:false} to omit or {present:true,value:...} to supply; null is distinct from omission. "
    "Typed maps are arrays of unique key/value entries. New entity UUIDs are proposed identities, never authority. "
    "Supply rationale, claimed benefit and explicit risks; do not invent analyses, ratings, source pins or defaults. "
    "Canonical validation may refuse the draft. Cite this actual successful call and reference its returned proposal ID in finish_answer. "
    "The source turn must complete before approval is possible. Only explicit owner review can approve, commit or undo; this tool never saves board changes."
)


class ModelDraftTools:
    def __init__(self,*,session_factory,scope):
        self.session_factory=session_factory
        self.scope=ModelDraftScope.model_validate(scope.model_dump(mode="python",warnings=False))

    def _create(self,call,operations):
        with self.session_factory() as db:
            return ModelDraftStore(db,self.scope).create(call,operations)

    async def execute(self,call,operations,*,check):
        await check()
        base=dict(call_id=call.id,tool=call.name,board_id=str(self.scope.board_id),rev=self.scope.revision,evidence=[],warnings=[])
        try:
            result=await asyncio.to_thread(self._create,call,operations)
        except HTTPException as error:
            status="invalid_request" if error.status_code in {400,403,404,409,410,422} else "unavailable" if error.status_code in {429,503} else "failed"
            # Application errors contain canonical diagnostics, never provider
            # bodies. Unexpected server details remain private.
            detail=error.detail if error.status_code<500 else "Draft creation is unavailable"
            result=ToolResult(**base,status=status,data={"http_status":error.status_code,"error":detail})
        except ValidationError as error:
            result=ToolResult(**base,status="invalid_request",data={"error":"The intent failed canonical validation", "issues":[{"path":list(item["loc"]),"type":item["type"]} for item in error.errors(include_input=False,include_context=False,include_url=False)[:20]]})
        except ValueError:
            result=ToolResult(**base,status="invalid_request",data={"error":"The intent failed canonical validation"})
        await check()
        return result
