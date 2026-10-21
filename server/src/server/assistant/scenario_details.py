"""Lossless bounded discovery of explicitly supplied scenario inputs."""
from __future__ import annotations

import json
from typing import Literal

from .engineering import scenario_digest

ScenarioSection = Literal["overview", "components", "traces", "spice_models", "spice_exclusions", "spice_scope", "spice_observations"]
PAGE_BYTES = 24000


def scenario_page(projection, scenario, scenario_id, request, cursors):
    section = request.scenario_section
    spice = scenario.spice
    target = None
    if request.target:
        kind, target = projection.resolve(request.target)
        allowed = {"trace"} if section == "traces" else {"net", "component"} if section == "spice_observations" else {"component"}
        if section == "overview" or kind not in allowed:
            raise ValueError("The target does not belong to this input section")
    if request.sources_only and section != "spice_models":
        raise ValueError("sources_only applies only to spice_models")
    sha = scenario_digest(scenario)
    binding = {"board_id": projection.board_id, "rev": projection.rev, "tool": "get_scenario_inputs",
               "scenario_id": scenario_id, "input_sha256": sha, "section": section, "target": target,
               "sources_only": request.sources_only, "limit": request.limit}
    offset = cursors.offset(request.cursor, binding)

    def component(uid):
        key = str(uid)
        row = projection.components.get(key)
        return {"component_id": key, "reference": row.reference if row else None}

    def net(uid):
        key = str(uid)
        row = projection.nets.get(key)
        return {"net_id": key, "name": row.name if row else None}

    def selected(uid):
        return target is None or str(uid) == target

    if section == "overview":
        # Text remains exact, including non-ASCII. Chunking avoids dropping long
        # assumptions when a provider's escaped JSON tool budget is smaller.
        rows = []
        texts = [("description", scenario.description)]
        if spice and spice.boundary_assumptions is not None:
            texts.append(("boundary_assumptions", spice.boundary_assumptions))
        for field, value in texts:
            for start in range(0, max(1, len(value)), 1000):
                rows.append({"field": field, "text": value[start:start+1000], "character_range": [start, min(start+1000, len(value))], "total_characters": len(value)})
    elif section == "components":
        rows = [{**value.model_dump(mode="json"), **component(value.component_id)} for value in scenario.components if selected(value.component_id)]
    elif section == "traces":
        rows = [value.model_dump(mode="json") for value in scenario.traces if selected(value.trace_id)]
    elif section == "spice_models":
        rows = [value for value in spice.elements if selected(value.component_id) and (not request.sources_only or value.model in {"voltage_source", "current_source"})] if spice else []
    elif section == "spice_exclusions":
        rows = [{**value.model_dump(mode="json"), **component(value.component_id)} for value in spice.excluded_devices if selected(value.component_id)] if spice else []
    elif section == "spice_scope":
        ids = spice.scope_component_ids if spice and spice.scope_component_ids is not None else [row.id for row in projection.components.values() if row.fitted] if spice else []
        rows = [component(uid) for uid in ids if selected(uid)]
    else:
        rows = []
        if spice:
            rows.extend({"quantity": "voltage", **net(uid)} for uid in spice.observe_net_ids if selected(uid))
            rows.extend({"quantity": "source_current", **component(uid), "direction": "positive into the positive logical pin"} for uid in spice.observe_voltage_source_ids if selected(uid))
    if offset > len(rows):
        raise ValueError("Cursor is outside this result")
    data = {"scenario_id": scenario_id, "name": scenario.name, "input_sha256": sha,
            "input_provenance": "user_supplied_unverified", "section": section, "target": target,
            "sources_only": request.sources_only, "has_spice": spice is not None,
            "scope": "subcircuit" if spice and spice.scope_component_ids is not None else "whole_board" if spice else None,
            "circuit_reference": net(spice.reference_net_id) if spice else None,
            "counts": {"components": len(scenario.components), "traces": len(scenario.traces), "spice_models": len(spice.elements) if spice else 0, "spice_exclusions": len(spice.excluded_devices) if spice else 0},
            "total_rows": len(rows), "rows": [], "complete": False, "next_cursor": None,
            "limitations": ["Inputs are unverified user assumptions, not device specifications or simulated results. Whole-board scope includes fitted devices; exclusions omit their loading."]}
    end = offset
    for row in rows[offset:offset+min(request.limit, 10)]:
        if section == "spice_models":
            connections = []
            terminals = projection.terminals.get(str(row.component_id), ())
            for polarity, pin in (("positive", row.positive_pin_id), ("negative", row.negative_pin_id)):
                assigned = sorted({terminal.net_id for terminal in terminals if terminal.pin_id == pin and terminal.net_id is not None}, key=str)
                connections.append({"polarity": polarity, "logical_pin_id": str(pin), "nets": [net(uid) for uid in assigned]})
            row = {**row.model_dump(mode="json"), **component(row.component_id), "connections": connections}
        data["rows"].append(row)
        if len(json.dumps(data, separators=(",", ":")).encode()) > PAGE_BYTES:
            data["rows"].pop()
            if end == offset:
                raise ValueError("An input row exceeds the bounded tool view; inspect the full saved scenario in the editor")
            break
        end += 1
    complete = end == len(rows)
    data.update(complete=complete, next_cursor=None if complete else cursors.next(end, binding))
    return data, complete
