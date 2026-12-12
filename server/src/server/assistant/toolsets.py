"""Discoverable tool schemas, independent of provider and user wording.

Groups control which schemas are sent, never ownership or mutation permission.
Every group retains the selector and typed final response.
"""
from typing import Literal

from .dcp import DcpModel

ToolsetName = Literal["navigation", "scenarios", "simulation", "geometry", "checks", "catalog", "catalog_compare", "edits"]


class SelectToolsetArgs(DcpModel):
    toolset: ToolsetName


COMMON_TOOLS = ("select_toolset", "finish_answer")
TOOLSETS = {
    "navigation": ("get_board_overview", "search_components", "get_component", "get_net", "get_connected_subgraph"),
    "scenarios": ("get_scenarios", "get_scenario_inputs", "analyze_power", "analyze_thermal", "analyze_trace"),
    "simulation": ("run_spice", "get_analysis", "list_analyses", "get_waveform_window"),
    "geometry": ("get_geometry_slice", "get_routing_summary", "get_stackup", "get_design_constraints"),
    "checks": ("run_erc", "run_drc"),
    # Keep exact comparison beside lookup/search: its candidates are often
    # already supplied by the request, so forcing another schema round-trip
    # wastes the per-turn input budget without improving authorization.
    "catalog": ("get_component_specs", "search_component_catalog", "compare_component_specs", "get_component_spec_detail"),
    "catalog_compare": ("compare_component_specs", "optimize_component_alternatives", "get_component_spec_detail"),
    "edits": ("list_edit_targets","get_edit_target","select_edit_operations","get_proposal_analysis","get_proposal_spice"),
}
SELECTOR_DESCRIPTION = (
    "Switch the tool schemas for the next step; call this alone. Replaces the current set, keeping earlier evidence. "
    "navigation: component search, board inventory, exact components/nets and electrical subgraphs. "
    "scenarios: saved assumptions/model bindings and power/thermal/trace calculators. "
    "simulation: submit SPICE jobs, inspect actual status/history and waveform windows. "
    "geometry: scoped routing aggregates, physical copper slices, stackup and design constraints. checks: ERC/DRC. "
    "catalog: exact owned reviewed source lookup, indexed source-predicate search, explicit pinned field comparison and section reads. "
    "catalog_compare: comparison-focused schemas and multi-condition baseline alternative evaluation with source-only Pareto frontiers. "
    "edits: exact canonical target identities, field discovery, lossless nanometre preimages, scoped reads of actual draft calculations/SPICE results and operation selection for an unapproved immutable draft; no approval or commit authority. "
    "Selection runs no analysis, supplies no engineering evidence and grants no permissions."
)


def tool_names(name: ToolsetName) -> frozenset[str]:
    return frozenset((*COMMON_TOOLS, *TOOLSETS[name]))
