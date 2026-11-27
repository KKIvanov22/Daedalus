"""Closed proposal intent contracts; canonical services still validate semantics.

These inputs confer no approval or mutation authority. Actor/project/board scope
belongs to the server. Operation IDs are allocated only when a new immutable
intent is admitted; an idempotent retry must reuse its stored prepared batch.
"""
from typing import Annotated, Literal, Union
import uuid

from pydantic import BeforeValidator, Field, StrictBool, StrictInt, StringConstraints, TypeAdapter, create_model, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from server.domain.commands import MAX_COMMIT_OPERATIONS
from server.domain.design_rules import DESIGN_RULE_MINIMUMS, valid_rule_value
from .dcp import DcpModel
from .proposal_analysis_contracts import AnalysisRequests, validate_analysis_requests


JSON_SAFE_INTEGER = 2**53-1
MAX_INTENT_BYTES = 131072
Coordinate = Annotated[StrictInt, Field(ge=-JSON_SAFE_INTEGER, le=JSON_SAFE_INTEGER)]
Distance = Annotated[StrictInt, Field(ge=1, le=JSON_SAFE_INTEGER)]
Clearance = Annotated[StrictInt, Field(ge=0, le=JSON_SAFE_INTEGER)]
Angle = Annotated[StrictInt, Field(ge=0, le=359)]
Name = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00-\x1f]*$")]
Text = Annotated[str, StringConstraints(strict=True, max_length=1000, pattern=r"^[^\x00-\x1f]*$")]
PropertyKey = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f]*$")]
Note = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=4000, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]*$")]
Properties = Annotated[dict[PropertyKey, Text], Field(max_length=64)]
IdentityMap = Annotated[dict[uuid.UUID, uuid.UUID], Field(max_length=512)]


def _omit_nonnullable_defaults(schema):
    for field in schema.get("properties",{}).values():
        if field.get("default",False) is None and field.get("type") != "null" and not any(item.get("type")=="null" for item in field.get("anyOf",[])):
            field.pop("default")


def _refine(schema, **constraints):
    _omit_nonnullable_defaults(schema)
    schema.update(constraints)


class Payload(DcpModel):
    model_config = {"json_schema_extra":_omit_nonnullable_defaults}


def _nonnull(value):
    if value is None:
        raise ValueError("Omit this field or supply its explicit value")
    return value


class PointNm(Payload):
    """Exact canonical integer nanometres, never rounded DCP micrometres."""
    x: Coordinate
    y: Coordinate


PolygonNm = Annotated[list[PointNm], Field(min_length=3, max_length=4096)]


class ComponentId(Payload):
    component_id: uuid.UUID


class NetId(Payload):
    net_id: uuid.UUID


class NetClassId(Payload):
    net_class_id: uuid.UUID


class TrackId(Payload):
    track_id: uuid.UUID


class ViaId(Payload):
    via_id: uuid.UUID


class ZoneId(Payload):
    zone_id: uuid.UUID


class GraphicId(Payload):
    graphic_id: uuid.UUID


class TransformComponent(ComponentId):
    position: PointNm


class RotateComponent(ComponentId):
    rotation_degrees: Angle


class LockComponent(ComponentId):
    locked: StrictBool


class UpdateProperties(ComponentId):
    model_config = {"json_schema_extra":lambda schema:_refine(schema,anyOf=[{"required":["value"]},{"required":["properties"]}])}
    value: Annotated[Text | SkipJsonSchema[None], BeforeValidator(_nonnull)] = None
    properties: Annotated[Properties | SkipJsonSchema[None], BeforeValidator(_nonnull)] = None

    @field_validator("properties", mode="before")
    @classmethod
    def property_keys_are_unambiguous(cls, value):
        if isinstance(value, dict) and len({str(key).strip() for key in value}) != len(value):
            raise ValueError("Property keys collide after normalization")
        return value

    @model_validator(mode="after")
    def supplied(self):
        if not {"value","properties"}.intersection(self.model_fields_set):
            raise ValueError("Supply a value or property change")
        return self


class MappedIdentities(Payload):
    @field_validator("terminal_map", "terminal_ids", mode="before", check_fields=False)
    @classmethod
    def no_normalized_key_collision(cls, value):
        if isinstance(value, dict):
            if len(value)>512 or len({uuid.UUID(str(key)) for key in value}) != len(value):
                raise ValueError("Identity map has duplicate or excessive keys")
        return value

    @field_validator("terminal_map", "terminal_ids", check_fields=False)
    @classmethod
    def one_to_one(cls, value):
        if value is not None and len(set(value.values())) != len(value):
            raise ValueError("Identity mapping must be one-to-one")
        return value


class PlaceComponent(MappedIdentities):
    component_id: uuid.UUID
    definition_id: uuid.UUID
    footprint_id: uuid.UUID
    reference: Name
    position: PointNm
    rotation_degrees: Angle = 0
    side: Literal["top","bottom"] = "top"
    value: Text = ""
    properties: Properties = Field(default_factory=dict)
    definition_version: Annotated[Annotated[StrictInt, Field(ge=1)] | SkipJsonSchema[None], BeforeValidator(_nonnull)] = None
    footprint_version: Annotated[Annotated[StrictInt, Field(ge=1)] | SkipJsonSchema[None], BeforeValidator(_nonnull)] = None
    terminal_ids: Annotated[IdentityMap | SkipJsonSchema[None], BeforeValidator(_nonnull)] = None

    _property_keys = field_validator("properties", mode="before")(UpdateProperties.property_keys_are_unambiguous.__func__)


class ReplacePackage(MappedIdentities):
    component_id: uuid.UUID
    source_definition_id: uuid.UUID
    source_footprint_id: uuid.UUID
    definition_id: uuid.UUID
    footprint_id: uuid.UUID
    terminal_map: IdentityMap


class BuiltinLibrary(Payload):
    generic_type: Name
    definition_id: uuid.UUID
    footprint_id: uuid.UUID


class CatalogLibrary(Payload):
    component_definition_version_id: uuid.UUID
    footprint_definition_version_id: uuid.UUID


class RemoveLibrary(Payload):
    model_config = {"json_schema_extra":lambda schema:_refine(schema,anyOf=[{"required":["definition_id"],"properties":{"definition_id":{"type":"string"}}},{"required":["footprint_id"],"properties":{"footprint_id":{"type":"string"}}}])}
    definition_id: uuid.UUID | None = None
    footprint_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def identified(self):
        if self.definition_id is None and self.footprint_id is None:
            raise ValueError("Identify a library entry to remove")
        return self


class EditOutline(Payload):
    vertices: PolygonNm
    cutouts: Annotated[Annotated[list[PolygonNm], Field(max_length=64)] | SkipJsonSchema[None], BeforeValidator(_nonnull)] = None


class SetRule(Payload):
    model_config = {"json_schema_extra":lambda schema:_refine(schema,allOf=[{
        "if":{"properties":{"rule":{"enum":[name for name,minimum in DESIGN_RULE_MINIMUMS.items() if minimum == 1]}}},
        "then":{"properties":{"value_nm":{"minimum":1}}}}])}
    rule: Literal[tuple(DESIGN_RULE_MINIMUMS)]
    value_nm: Clearance

    @model_validator(mode="after")
    def valid_value(self):
        if not valid_rule_value(self.rule,self.value_nm):
            raise ValueError("Rule value is outside its canonical nanometre bounds")
        return self


class AddGraphic(GraphicId):
    model_config = {"json_schema_extra":lambda schema:_refine(schema,allOf=[{"if":{"properties":{"kind":{"const":"line"}}},"then":{"properties":{"points":{"maxItems":2}}},"else":{"properties":{"points":{"minItems":3}}}}])}
    layer_id: uuid.UUID
    kind: Literal["line","polygon"]
    points: Annotated[list[PointNm], Field(min_length=2, max_length=3)]
    stroke_width_nm: Distance = 150_000

    @model_validator(mode="after")
    def point_count(self):
        if len(self.points) != (2 if self.kind == "line" else 3):
            raise ValueError("Line graphics need two points; polygon graphics need three")
        return self


class AddZone(ZoneId):
    model_config = {"json_schema_extra":lambda schema:_refine(schema,anyOf=[{"required":["keepout"],"properties":{"keepout":{"const":True}}},{"required":["net_id"],"properties":{"net_id":{"type":"string"}}}])}
    net_id: uuid.UUID | None = None
    layer_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=64, json_schema_extra={"uniqueItems":True})]
    outline: PolygonNm
    holes: Annotated[list[PolygonNm], Field(max_length=64)] = Field(default_factory=list)
    clearance_nm: Annotated[Clearance | SkipJsonSchema[None], BeforeValidator(_nonnull)] = None
    min_thickness_nm: Annotated[Distance | SkipJsonSchema[None], BeforeValidator(_nonnull)] = None
    priority: Coordinate = 0
    keepout: StrictBool = False

    @model_validator(mode="after")
    def net_and_layers(self):
        if len(set(self.layer_ids)) != len(self.layer_ids):
            raise ValueError("Zone layers must be distinct")
        if self.net_id is None and not self.keepout:
            raise ValueError("Copper zones require a net")
        return self


class CreateNet(NetId):
    name: Name
    class_id: uuid.UUID | None = None


class RenameNet(NetId):
    name: Name


class AssignNetClass(NetId):
    class_id: uuid.UUID | None


class CreateNetClass(NetClassId):
    name: Name
    track_width_nm: Distance
    clearance_nm: Distance
    via_diameter_nm: Distance
    via_drill_nm: Distance

    @model_validator(mode="after")
    def via_dimensions(self):
        if self.via_drill_nm >= self.via_diameter_nm:
            raise ValueError("Via drill must be smaller than diameter")
        return self


class AssignPad(Payload):
    terminal_id: uuid.UUID
    net_id: uuid.UUID | None


class SegmentNm(Payload):
    start: PointNm
    end: PointNm


class AddTrack(TrackId, SegmentNm):
    net_id: uuid.UUID
    layer_id: uuid.UUID
    width_nm: Distance


class RestoreTrack(TrackId):
    net_id: uuid.UUID
    layer_id: uuid.UUID
    width_nm: Distance
    segments: Annotated[list[SegmentNm], Field(min_length=1, max_length=1000)]


class AddVia(ViaId):
    net_id: uuid.UUID
    position: PointNm
    start_layer_id: uuid.UUID
    end_layer_id: uuid.UUID
    diameter_nm: Distance
    drill_nm: Distance
    via_type: Literal["through"] = "through"

    @model_validator(mode="after")
    def dimensions(self):
        if self.drill_nm >= self.diameter_nm or self.start_layer_id == self.end_layer_id:
            raise ValueError("Via needs a smaller drill and distinct copper layers")
        return self


OPERATION_PAYLOADS = {
    "replace_component_package":ReplacePackage, "add_builtin_library_entry":BuiltinLibrary,
    "edit_board_outline":EditOutline, "add_catalog_library_entry":CatalogLibrary,
    "set_rule":SetRule,
    "remove_board_library_entry":RemoveLibrary, "add_graphic":AddGraphic, "delete_graphic":GraphicId,
    "add_zone":AddZone, "delete_zone":ZoneId, "create_net":CreateNet,
    "create_net_class":CreateNetClass, "delete_net_class":NetClassId, "assign_net_class":AssignNetClass,
    "delete_net":NetId, "place_component":PlaceComponent, "move_component":TransformComponent,
    "rotate_component":RotateComponent, "flip_component":ComponentId, "delete_component":ComponentId,
    "set_component_locked":LockComponent, "update_component_properties":UpdateProperties,
    "rename_net":RenameNet, "assign_pad_to_net":AssignPad, "add_track_segment":AddTrack,
    "delete_track":TrackId, "restore_track":RestoreTrack, "add_via":AddVia, "delete_via":ViaId,
}
_operations = tuple(create_model("".join(word.title() for word in name.split("_"))+"Operation", __base__=DcpModel, type=(Literal[name], ...), payload=(payload, ...)) for name,payload in OPERATION_PAYLOADS.items())
ProposalOperation = Annotated[Union[_operations], Field(discriminator="type")]
OPERATION = TypeAdapter(ProposalOperation)


class ProposalIntent(DcpModel):
    """Unapproved claimed intent, at most 128 KiB of normalized UTF-8 JSON.

    Shape validation does not establish engineering benefit or physical
    validity. The owned base snapshot and canonical command validators do.
    """
    rationale: Note
    expected_benefit: Note
    risks: Annotated[list[Note], Field(max_length=16)]
    operations: Annotated[list[ProposalOperation], Field(min_length=1, max_length=MAX_COMMIT_OPERATIONS)]
    analysis_requests: AnalysisRequests = Field(default_factory=list,description="Optional requested power/thermal/trace estimates using existing saved scenarios from this exact base revision and explicit canonical target UUIDs. Inputs remain user assertions; no engineering or approval authority is granted.")

    _analysis_requests=field_validator("analysis_requests")(validate_analysis_requests)

    @model_validator(mode="after")
    def byte_budget(self):
        if len(self.model_dump_json(exclude_unset=True).encode("utf-8")) > MAX_INTENT_BYTES:
            raise ValueError("Proposal intent exceeds 128 KiB")
        return self


class CreateProposalRequest(ProposalIntent):
    client_request_id: uuid.UUID
    expected_revision_id: uuid.UUID


def prepare_intent(service, board, base_revision_id, intent:ProposalIntent):
    # Always revalidate a detached copy, including models altered with copy()
    # or mutable nested values. Call only for new admission, never retry lookup.
    # Python mode preserves an invalid bool assigned to an integer field; JSON
    # serialization can otherwise turn it into 1 before validation sees it.
    raw = intent.model_dump(mode="python", exclude_unset=True, warnings=False)
    if isinstance(intent,CreateProposalRequest):
        request = CreateProposalRequest.model_validate(raw)
        if request.expected_revision_id != base_revision_id:
            raise ValueError("Requested revision does not match the bound preparation base")
        raw = request.model_dump(mode="python", exclude_unset=True, exclude={"client_request_id","expected_revision_id"})
    intent = ProposalIntent.model_validate(raw)
    operations = [{"operation_id":str(uuid.uuid4()), "operation_version":1, **item.model_dump(mode="json", exclude_unset=True)} for item in intent.operations]
    return service.prepare_operations(board, base_revision_id, operations)
