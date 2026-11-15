"""Typed, bounded read tools over one authorized revision."""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal
import uuid

from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import Field

from server.domain.serialization import to_payload
from server.domain.validation import validate_board

from .context import BoardProjection
from .dcp import DcpModel, Rect, Revision, ToolResult, packet
from .engineering import ScenarioInput, analyze_components, analyze_trace
from .scenario_details import ScenarioSection, scenario_page
from .edit_targets import EditCollection, FieldName, GetEditTargetArgs, ListEditTargetsArgs, target_fields, list_targets


class ReadRequest(DcpModel):
    expected_rev: Revision
    tool: Literal["get_board_overview", "search_components", "get_component", "get_net", "get_connected_subgraph", "get_geometry_slice", "get_routing_summary", "get_stackup", "get_design_constraints", "run_erc", "run_drc", "get_scenarios", "get_scenario_inputs", "analyze_power", "analyze_thermal", "analyze_trace", "list_edit_targets", "get_edit_target"]
    target: Annotated[str, Field(max_length=255)] | None = None
    anchors: Annotated[list[str], Field(max_length=100)] = Field(default_factory=list)
    hops: Annotated[int, Field(strict=True, ge=0, le=8)] = 1
    limit: Annotated[int, Field(strict=True, ge=1, le=1000)] = 100
    cursor: Annotated[str, Field(max_length=2048)] | None = None
    area_um: Rect | None = None
    layers: Annotated[list[str], Field(max_length=64)] = Field(default_factory=list)
    nets: Annotated[list[str], Field(max_length=100)] = Field(default_factory=list)
    scenario_id: uuid.UUID | None = None
    scenario_section: ScenarioSection = "overview"
    sources_only: Annotated[bool, Field(strict=True)] = False
    query: Annotated[str, Field(max_length=200)] = ""
    component_kind: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    side: Literal["top", "bottom"] | None = None
    fitted: Annotated[bool, Field(strict=True)] | None = None
    collection: EditCollection | None = None
    fields: Annotated[list[FieldName],Field(max_length=16)] = Field(default_factory=list)
    max_characters: Annotated[int,Field(strict=True,ge=128,le=4096)] = 1024


class CursorCodec:
    def __init__(self, secret: str):
        self.signer = URLSafeTimedSerializer(secret, salt="assistant-read-cursor-v1")

    def offset(self, cursor: str | None, binding: dict) -> int:
        if cursor is None:
            return 0
        try:
            data = self.signer.loads(cursor, max_age=3600)
            if data["binding"] != binding or type(data["offset"]) is not int or data["offset"] < 0:
                raise ValueError("Invalid cursor scope")
            return data["offset"]
        except (BadSignature, KeyError, TypeError) as error:
            raise ValueError("Invalid or expired cursor") from error

    def next(self, offset: int, binding: dict) -> str:
        return self.signer.dumps({"binding": binding, "offset": offset})


class ReadTools:
    def __init__(self, projection: BoardProjection, cursors: CursorCodec, scenarios: dict[str, ScenarioInput] | None = None, *, owner_user_id=None,max_bytes=32000):
        self.projection = projection
        self.cursors = cursors
        self.scenarios = scenarios if scenarios is not None else {}
        self.owner_user_id,self.max_bytes=owner_user_id,max_bytes

    def execute(self, request: ReadRequest, *, call_id: str | None = None) -> ToolResult:
        projection = self.projection
        result = dict(call_id=call_id or str(uuid.uuid4()), tool=request.tool, board_id=projection.board_id, rev=projection.rev, evidence=[], warnings=[])
        if request.expected_rev != projection.rev:
            return ToolResult(**result, status="stale_revision", data={"expected_rev": request.expected_rev, "current_rev": projection.rev})
        try:
            data, complete = self._read(request,envelope=result)
        except ValueError as error:
            return ToolResult(**result, status="invalid_request", data={"error": str(error)})
        result["evidence"] = [f"board:{projection.board_id}:{projection.rev}"]
        return ToolResult(**result, status="ok" if complete else "partial", data=data)

    def _read(self, request: ReadRequest, *, envelope=None) -> tuple[dict, bool]:
        projection = self.projection
        board = projection._board
        tool = request.tool
        if tool in {"list_edit_targets","get_edit_target"}:
            def fits(data):
                outer={**envelope,"evidence":[f"board:{projection.board_id}:{projection.rev}"]}
                result=ToolResult(**outer,status="ok" if data["complete"] else "partial",data=data)
                return len(json.dumps(packet(result),separators=(",",":")).encode())<=self.max_bytes
            if tool=="list_edit_targets":
                args=ListEditTargetsArgs(collection=request.collection,query=request.query,limit=min(request.limit,50),cursor=request.cursor)
                return list_targets(projection,args,self.cursors,self.owner_user_id,fits)
            args=GetEditTargetArgs(collection=request.collection,target=request.target,fields=request.fields,max_characters=request.max_characters,cursor=request.cursor)
            return target_fields(projection,args,self.cursors,self.owner_user_id,fits)
        if request.cursor and tool not in {"get_net", "run_erc", "run_drc", "get_geometry_slice", "get_routing_summary", "search_components", "get_scenarios", "get_scenario_inputs"}:
            raise ValueError("This tool does not accept a cursor")
        binding = {"board_id": projection.board_id, "rev": projection.rev, "tool": tool, "target": request.target, "limit": request.limit}
        if tool == "get_board_overview":
            return projection.overview(), True
        if tool in {"search_components", "get_routing_summary"}:
            from .inspection import component_search, routing_summary
            return (component_search if tool == "search_components" else routing_summary)(projection, request, self.cursors)
        if tool == "get_scenario_inputs":
            scenario = self.scenarios.get(str(request.scenario_id))
            if scenario is None:
                raise ValueError("Select a saved scenario belonging to this board revision")
            return scenario_page(projection, scenario, str(request.scenario_id), request, self.cursors)
        if tool == "get_scenarios":
            offset = self.cursors.offset(request.cursor, binding)
            catalog = getattr(self.scenarios, "summaries", None)
            entries = list(catalog.items() if catalog is not None else self.scenarios.items())
            if offset > len(entries):
                raise ValueError("Cursor is outside this result")
            end = min(offset + min(request.limit, 20), len(entries))
            complete = end == len(entries)
            return {"scenarios": [value if catalog is not None else {"scenario_id": key, "name": value.name, "component_count": len(value.components), "trace_count": len(value.traces),
                                   "has_spice": value.spice is not None, "spice_model_count": len(value.spice.elements) if value.spice else 0,
                                   "spice_exclusion_count": len(value.spice.excluded_devices) if value.spice else 0,
                                   "spice_scope": "subcircuit" if value.spice and value.spice.scope_component_ids is not None else "whole_board" if value.spice else None}
                                  for key, value in entries[offset:end]], "input_provenance": "user_supplied_unverified", "complete": complete, "next_cursor": None if complete else self.cursors.next(end, binding)}, complete
        if tool in {"analyze_power", "analyze_thermal", "analyze_trace"}:
            scenario = self.scenarios.get(str(request.scenario_id))
            if scenario is None:
                raise ValueError("Select a saved scenario belonging to this board revision; ask the user to supply operating assumptions if none exists")
            if tool == "analyze_trace":
                if not request.target:
                    raise ValueError("Trace UID is required")
                data = analyze_trace(board, scenario, request.target)
            else:
                targets = [projection.component(target).uid for target in request.anchors]
                data = analyze_components(board, scenario, targets, thermal=tool == "analyze_thermal")
            return {"scenario_id": str(request.scenario_id), **data}, data.get("complete", data.get("status") == "estimated")
        if tool == "get_geometry_slice":
            from .geometry import geometry_page
            if request.area_um is None:
                raise ValueError("Geometry area is required")
            data = geometry_page(projection, area_um=request.area_um, layers=request.layers, nets=request.nets, limit=request.limit, cursor=request.cursor, cursors=self.cursors)
            return data, data["geometry"]["complete"]
        if tool == "get_component":
            if not request.target:
                raise ValueError("Component target is required")
            return {"component": packet(projection.component(request.target))}, True
        if tool == "get_connected_subgraph":
            graph = projection.graph(request.anchors, hops=request.hops, max_nodes=request.limit)
            return {"components": [packet(projection.component(str(key))) for key in graph.component_ids], "nets": [packet(projection.net(str(key))) for key in graph.net_ids], "complete": graph.complete, "omitted": list(graph.omitted), "scope": {"anchors": request.anchors, "hops": request.hops, "max_nodes": request.limit}}, graph.complete
        if tool == "get_net":
            if not request.target:
                raise ValueError("Net target is required")
            net = projection.net(request.target)
            members = projection.members.get(net.uid, ())
            offset = self.cursors.offset(request.cursor, binding)
            if offset > len(members):
                raise ValueError("Cursor is outside this result")
            end = min(offset + request.limit, len(members))
            complete = end == len(members)
            return {"net": packet(net), "members": [{"uid": key, "ref": projection.components[key].reference} for key in members[offset:end]], "total_members": len(members), "complete": complete, "next_cursor": None if complete else self.cursors.next(end, binding), "routing_status": "not_evaluated"}, complete
        if tool == "get_stackup":
            return {"layers": [to_payload(layer) for layer in sorted(board.layers, key=lambda item: item.order)], "board_thickness_nm": board.thickness_nm, "assumptions": [], "limitations": ["Missing stackup values remain unknown; no material defaults inferred."]}, True
        if tool == "get_design_constraints":
            return {"constraints": to_payload(board.constraints), "net_classes": to_payload(board.net_classes), "source": "design_constraint"}, True
        if tool in {"run_erc", "run_drc"}:
            # Invoke the existing domain engine; ordinal IDs are stable at a revision.
            report = validate_board(board)
            category = "erc" if tool == "run_erc" else "drc"
            violations = [{"id": f"violation:{projection.board_id}:{projection.rev}:{ordinal}", **to_payload(item)} for ordinal, item in enumerate(report.violations) if item.category.value == category]
            offset = self.cursors.offset(request.cursor, binding)
            if offset > len(violations):
                raise ValueError("Cursor is outside this result")
            end = min(offset + request.limit, len(violations))
            complete = end == len(violations)
            return {"violations": violations[offset:end], "total_violations": len(violations), "complete": complete, "next_cursor": None if complete else self.cursors.next(end, binding), "engine": "daedalus-validation", "engine_version": "1", "configuration_sha256": hashlib.sha256(json.dumps(to_payload(board.constraints), sort_keys=True).encode()).hexdigest(), "assumptions": ["Checks use the saved canonical board and its explicit constraints."], "limitations": ["A passing rule check does not establish electrical functionality or manufacturing readiness."]}, complete
        raise ValueError("Unsupported read tool")
