"""Bounded DCP projections over a private immutable revision snapshot.

Coordinates follow the editor's board-local axes and rotation convention. Only
the read projection rounds nm to um (nearest, ties away from zero). Mutations
must use the original canonical coordinates and editor commands.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
import uuid

from server.domain.board import Board, LayerKind

from .dcp import BoardInfo, Component, Context, Net, Pin, Query, Rect, Scope


def um(nm: int) -> int:
    return (1 if nm >= 0 else -1) * ((abs(nm) + 500) // 1000)


@dataclass(frozen=True)
class GraphPage:
    component_ids: tuple[uuid.UUID, ...]
    net_ids: tuple[uuid.UUID, ...]
    complete: bool
    omitted: tuple[str, ...]


class BoardProjection:
    def __init__(self, board: Board):
        # Isolate even callers that still hold a mutable domain board instance.
        self._board = deepcopy(board)
        board = self._board
        self.components = {str(item.id): item for item in board.components}
        self.references: dict[str, list[str]] = defaultdict(list)
        for item in board.components:
            self.references[item.reference].append(str(item.id))
        self.nets = {str(item.id): item for item in board.nets}
        self.physical = {}
        for kind, items in (("trace", board.traces), ("via", board.vias), ("pad", board.terminals), ("zone", board.zones), ("layer", board.layers), ("graphic", board.graphics)):
            for item in items:
                self.physical[str(item.id)] = (kind, item)
        self.net_names: dict[str, list[str]] = defaultdict(list)
        for item in board.nets:
            self.net_names[item.name].append(str(item.id))
        self.definitions = {item.id: item for item in board.component_definitions}
        self.footprints = {item.id: item for item in board.footprint_definitions}
        self.component_nets: dict[str, set[str]] = defaultdict(set)
        self.net_components: dict[str, set[str]] = defaultdict(set)
        self.terminals: dict[str, list] = defaultdict(list)
        for terminal in board.terminals:
            component_id, net_id = str(terminal.component_id), str(terminal.net_id)
            self.terminals[component_id].append(terminal)
            if net_id in self.nets and component_id in self.components:
                self.component_nets[component_id].add(net_id)
                self.net_components[net_id].add(component_id)
        # Sort once per revision, never repeatedly scan high-fanout nets.
        self.members = {key: tuple(sorted(value)) for key, value in self.net_components.items()}

    @property
    def board_id(self) -> str:
        return str(self._board.id)

    @property
    def rev(self) -> int:
        return self._board.revision

    def resolve(self, value: str) -> tuple[str, str]:
        if value in self.components:
            return "component", value
        if value in self.nets:
            return "net", value
        if value in self.physical:
            return self.physical[value][0], value
        matches = [("component", key) for key in self.references.get(value, ())]
        matches += [("net", key) for key in self.net_names.get(value, ())]
        if len(matches) != 1:
            raise ValueError("Unknown or ambiguous board entity")
        return matches[0]

    def graph(self, anchors: list[str], *, hops: int = 1, max_nodes: int = 100) -> GraphPage:
        if isinstance(hops, bool) or not 0 <= hops <= 8:
            raise ValueError("hops must be between 0 and 8")
        if isinstance(max_nodes, bool) or not 1 <= max_nodes <= 1000:
            raise ValueError("max_nodes must be between 1 and 1000")
        if not 1 <= len(anchors) <= min(100, max_nodes):
            raise ValueError("Provide 1 to min(100, max_nodes) anchors")
        resolved = set()
        for value in anchors:
            kind, key = self.resolve(value)
            if kind in {"component", "net"}:
                resolved.add((kind, key))
            else:
                item = self.physical[key][1]
                if kind == "pad":
                    resolved.add(("component", str(item.component_id)))
                net_id = str(getattr(item, "net_id", None))
                if net_id in self.nets:
                    resolved.add(("net", net_id))
                elif kind != "pad":
                    raise ValueError("Graph anchor has no assigned electrical net")
        resolved = sorted(resolved)
        components: set[str] = set()
        nets: set[str] = set()
        omitted: set[str] = set()

        def add(kind: str, key: str) -> bool:
            target = components if kind == "component" else nets
            if key in target:
                return True
            if len(components) + len(nets) >= max_nodes:
                omitted.add("graph_node_limit")
                return False
            target.add(key)
            return True

        for kind, key in resolved:
            add(kind, key)
        # A net anchor explicitly requests its bounded membership, even at 0 hops.
        for kind, key in resolved:
            if kind == "net":
                for member in self.members.get(key, ()):
                    if not add("component", member):
                        break
        frontier = set(components)
        expanded_nets = set(nets)
        for _ in range(hops):
            next_frontier: set[str] = set()
            for component_id in sorted(frontier):
                for net_id in sorted(self.component_nets.get(component_id, ())):
                    if not add("net", net_id):
                        break
                    if net_id in expanded_nets:
                        continue
                    expanded_nets.add(net_id)
                    for member in self.members.get(net_id, ()):
                        present = member in components
                        if not add("component", member):
                            break
                        if not present:
                            next_frontier.add(member)
            frontier = next_frontier
            if not frontier or omitted:
                break
        return GraphPage(tuple(uuid.UUID(key) for key in sorted(components)), tuple(uuid.UUID(key) for key in sorted(nets)), not omitted, tuple(sorted(omitted)))

    def component(self, key: str) -> Component:
        kind, key = self.resolve(key)
        if kind != "component":
            raise ValueError("Expected a component")
        instance = self.components[key]
        definition = self.definitions.get(instance.definition_id)
        footprint = self.footprints.get(instance.footprint_id)
        pins: list[Pin] = []
        # A logical pin may map to multiple physical pads. Preserve each mapping.
        for pin in definition.pins if definition else ():
            terminals = sorted((item for item in self.terminals.get(key, ()) if item.pin_id == pin.id), key=lambda item: str(item.id))
            if not terminals:
                pins.append(Pin(num=pin.number, name=pin.name or None, net="", pad_id=None))
            for terminal in terminals:
                net = self.nets.get(str(terminal.net_id))
                pins.append(Pin(num=pin.number, name=pin.name or None, net=net.name if net else "", pad_id=str(terminal.id)))
        return Component(ref=instance.reference, uid=key, kind=definition.generic_type if definition else "unknown", value=instance.value, mpn=definition.mpn if definition else None, footprint=footprint.name if footprint else "", pos_um=(um(instance.position.x), um(instance.position.y)), rot_deg=instance.rotation_degrees, side=instance.side, pins=pins)

    def net(self, key: str) -> Net:
        kind, key = self.resolve(key)
        if kind != "net":
            raise ValueError("Expected a net")
        net = self.nets[key]
        # Labels alone do not prove nominal voltage or power/ground behavior.
        return Net(name=net.name, uid=key, nominal_v=None, kind="unknown")

    def overview(self) -> dict:
        board = self._board
        return {"components": len(board.components), "nets": len(board.nets), "terminals": len(board.terminals), "traces": len(board.traces), "vias": len(board.vias), "zones": len(board.zones), "geometry_convention": "board-local editor axes/rotation; integer um rounded from canonical nm; logical net membership does not imply routed connectivity"}

    def context(self, *, request_id: str, session_id: str, text: str, selected: list[str], viewport_um: Rect | None = None, level: str = "L0", hops: int = 1, max_nodes: int = 100) -> Context:
        if level not in {"L0", "L1"}:
            raise ValueError("Initial context must be L0 or L1")
        if len(selected) > 100:
            raise ValueError("At most 100 selected entities")
        resolved = [self.resolve(value) for value in selected]
        if viewport_um and (viewport_um[0] > viewport_um[2] or viewport_um[1] > viewport_um[3]):
            raise ValueError("Invalid viewport rectangle")
        graph = self.graph(selected, hops=hops, max_nodes=max_nodes) if selected and level == "L1" else GraphPage((), (), True, ())
        board = self._board
        bbox = board.outline.bounding_box
        omitted = ["raw_copper_geometry", "thermal_stackup", "datasheet_details", "canonical_submicrometer_precision"]
        if level == "L0":
            omitted.append("electrical_neighborhood")
        omitted.extend(graph.omitted)
        return Context(request_id=request_id, session_id=session_id, board=BoardInfo(id=self.board_id, rev=self.rev, name=board.name, units="um", bbox_um=(um(bbox.min_x), um(bbox.min_y), um(bbox.max_x), um(bbox.max_y)), layers=[item.name for item in sorted(board.layers, key=lambda item: item.order) if item.enabled and item.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}]), query=Query(text=text, selected=[key for _, key in resolved], viewport_um=viewport_um), scope=Scope(level=level, anchor_refs=[key for _, key in resolved], nets=[self.nets[str(key)].name for key in graph.net_ids], radius_hops=hops if level == "L1" else 0, complete=graph.complete, omitted=omitted), components=[self.component(str(key)) for key in graph.component_ids], nets=[self.net(str(key)) for key in graph.net_ids], facts=[])
