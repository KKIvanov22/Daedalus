"""Strict DCP v1 transport models; never use these as the canonical CAD model."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, TypeAdapter, model_validator

Vec2 = tuple[StrictInt, StrictInt]
Rect = tuple[StrictInt, StrictInt, StrictInt, StrictInt]
Revision = Annotated[StrictInt, Field(ge=0)]


class DcpModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)


class BoardInfo(DcpModel):
    id: str
    rev: Revision
    name: str
    units: Literal["um"] = "um"
    bbox_um: Rect
    layers: list[str]


class Query(DcpModel):
    text: str
    selected: list[str]
    viewport_um: Rect | None


class Scope(DcpModel):
    level: Literal["L0", "L1", "L2"]
    anchor_refs: list[str]
    nets: list[str]
    radius_hops: Annotated[StrictInt, Field(ge=0, le=8)]
    complete: bool
    omitted: list[str]
    next_cursor: str | None = None


class Pin(DcpModel):
    num: str
    net: str
    name: str | None = None
    pad_id: str | None = None


class Component(DcpModel):
    ref: str
    uid: str | None = None
    kind: str
    value: str
    mpn: str | None
    footprint: str
    pos_um: Vec2
    rot_deg: float
    side: Literal["top", "bottom"]
    pins: list[Pin]
    model_refs: list[str] = Field(default_factory=list)


class Net(DcpModel):
    name: str
    uid: str | None = None
    nominal_v: float | None
    kind: Literal["signal", "power", "ground", "clock", "differential", "unknown"] = "unknown"


class Fact(DcpModel):
    id: str
    name: str
    value: str | float | bool | None
    source: Literal["design_constraint", "user_constraint", "measured", "simulated", "calculated", "datasheet", "library", "other"]
    refs: list[str]


class Envelope(DcpModel):
    schema_version: Literal["dcp/1.0"] = Field(default="dcp/1.0", alias="schema")


class Context(Envelope):
    kind: Literal["context"] = "context"
    request_id: str
    session_id: str
    board: BoardInfo
    query: Query
    scope: Scope
    components: list[Component]
    nets: list[Net]
    facts: list[Fact]


class ToolResult(Envelope):
    kind: Literal["tool_result"] = "tool_result"
    call_id: str
    tool: str
    board_id: str
    rev: Revision
    status: Literal["ok", "partial", "queued", "invalid_request", "stale_revision", "unavailable", "failed"]
    data: dict[str, Any]
    evidence: list[str]
    warnings: list[str]


class GeometryZone(DcpModel):
    uid: str
    net: str
    layer: str
    filled_area_um2: StrictInt
    polygon_ref: str


SEGMENT_COLUMNS = ["uid", "net", "layer", "x1_um", "y1_um", "x2_um", "y2_um", "width_um"]
VIA_COLUMNS = ["uid", "net", "x_um", "y_um", "drill_um", "diameter_um", "from_layer", "to_layer"]


class GeometrySlice(Envelope):
    kind: Literal["geometry_slice"] = "geometry_slice"
    board_id: str
    rev: Revision
    area_um: Rect
    layers: list[str]
    segment_columns: list[str] = Field(default_factory=lambda: SEGMENT_COLUMNS.copy())
    segments: list[tuple[str, str, str, StrictInt, StrictInt, StrictInt, StrictInt, StrictInt]]
    via_columns: list[str] = Field(default_factory=lambda: VIA_COLUMNS.copy())
    vias: list[tuple[str, str, StrictInt, StrictInt, StrictInt, StrictInt, str, str]]
    zones: list[GeometryZone]
    complete: bool
    next_cursor: str | None

    @model_validator(mode="after")
    def check_columns(self):
        if self.segment_columns != SEGMENT_COLUMNS or self.via_columns != VIA_COLUMNS:
            raise ValueError("Geometry column order must match DCP v1")
        return self


class Change(DcpModel):
    op: Literal["add", "replace", "remove"]
    entity: str
    id: str
    field: str
    value: Any


class RevisionDelta(Envelope):
    kind: Literal["revision_delta"] = "revision_delta"
    board_id: str
    base_rev: Revision
    new_rev: Revision
    changes: list[Change]
    invalidates: list[str]
    electrical_netlist_changed: bool


EntityType = Literal["component", "net", "trace", "via", "pad", "rule_violation", "area"]


class Highlight(DcpModel):
    entity_type: EntityType
    id: str
    style: Literal["warning", "context", "success", "selected"]


class Action(DcpModel):
    type: Literal["focus_entity", "request_analysis", "show_proposal"]
    entity_type: EntityType | None = None
    id: str | None = None
    analysis: str | None = None
    target_id: str | None = None
    proposal_id: str | None = None

    @model_validator(mode="after")
    def check_target(self):
        if self.type == "focus_entity" and (not self.id or not self.entity_type):
            raise ValueError("Focus requires entity type and ID")
        if self.type == "request_analysis" and (not self.analysis or not self.target_id):
            raise ValueError("Analysis requires analysis and target ID")
        if self.type == "show_proposal" and not self.proposal_id:
            raise ValueError("Proposal action requires proposal ID")
        return self


class AssistantResponse(Envelope):
    kind: Literal["assistant_response"] = "assistant_response"
    board_id: str
    rev: Revision
    answer_markdown: str
    certainty: Literal["confirmed", "estimated", "hypothesis", "insufficient_evidence"]
    evidence_ids: list[str]
    highlights: list[Highlight]
    actions: list[Action]
    limitations: list[str]
    proposal_id: str | None


class ProposedEdit(Envelope):
    kind: Literal["proposed_edit"] = "proposed_edit"
    board_id: str
    base_rev: Revision
    rationale: str
    operations: list[dict[str, Any]]
    proposal_id: str | None


DcpEnvelope = Annotated[Context | ToolResult | GeometrySlice | RevisionDelta | AssistantResponse | ProposedEdit, Field(discriminator="kind")]
envelope_adapter = TypeAdapter(DcpEnvelope)


def packet(model: DcpModel) -> dict[str, Any]:
    """JSON-compatible payload with protocol aliases and absent optional fields omitted."""
    def encode(value):
        if isinstance(value, DcpModel):
            return {field.alias or name: encode(getattr(value, name))
                    for name, field in type(value).model_fields.items()
                    if field.is_required() or name in value.model_fields_set or getattr(value, name) is not None}
        if isinstance(value, (tuple, list)):
            return [encode(item) for item in value]
        if isinstance(value, dict):
            return {key: encode(item) for key, item in value.items()}
        return value
    return encode(model)
