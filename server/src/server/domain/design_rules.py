"""Canonical manufacturing rule names and exact integer-nanometre bounds."""

JSON_SAFE_INTEGER = 2**53 - 1
DESIGN_RULE_MINIMUMS = {
    "min_trace_width_nm":1, "min_clearance_nm":0, "min_via_diameter_nm":1,
    "min_drill_nm":1, "min_annular_ring_nm":0, "hole_to_hole_clearance_nm":0,
    "copper_to_edge_nm":0,
}


def valid_rule_value(rule, value):
    return isinstance(rule,str) and rule in DESIGN_RULE_MINIMUMS and type(value) is int and DESIGN_RULE_MINIMUMS[rule] <= value <= JSON_SAFE_INTEGER
