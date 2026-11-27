"""Reproducible synthetic scope study; no database, inference or credentials."""
import hashlib
import json
import math
import random
from time import perf_counter_ns
from typing import Annotated, Literal
import uuid

from pydantic import Field, model_validator

from server.domain.board import Board, ComponentDefinition, ComponentInstance, FootprintDefinition, Layer, LayerKind, Net, PadDefinition, PadTerminal, PinDefinition, PinElectricalType
from server.domain.geometry import Point2D, Polygon
from server.domain.serialization import from_payload, to_payload
from server.domain.validation import StructuralRule
from .context import BoardProjection
from .dcp import DcpModel, packet
from .reads import CursorCodec, ReadRequest, ReadTools


Positive=Annotated[int,Field(strict=True,gt=0)]
Seeds=Annotated[list[Annotated[int,Field(strict=True,ge=0,le=2**32-1)]],Field(min_length=1,max_length=10)]


class ScopeGates(DcpModel):
    cold_projection_p95_ms: Positive
    warm_context_p95_ms: Positive
    membership_page_p95_ms: Positive
    l0_max_bytes: Positive
    l1_max_bytes: Positive
    membership_page_max_bytes: Positive


class ScopeStudy(DcpModel):
    schema_: Literal["assistant_scope_study/1"]=Field(alias="schema")
    components: Annotated[int,Field(strict=True,ge=4,le=20000)]
    development_seeds: Seeds
    audit_seeds: Seeds
    topologies: Annotated[list[Literal["local_islands","shared_return"]],Field(min_length=1,max_length=2)]
    cold_repeats: Annotated[int,Field(strict=True,ge=1,le=10)]
    warm_repeats: Annotated[int,Field(strict=True,ge=2,le=100)]
    graph_nodes: Annotated[int,Field(strict=True,ge=10,le=1000)]
    membership_page_size: Annotated[int,Field(strict=True,ge=1,le=1000)]
    gates: ScopeGates

    @model_validator(mode="after")
    def independent_seeds(self):
        all_seeds=self.development_seeds+self.audit_seeds
        if len(set(all_seeds))!=len(all_seeds) or len(set(self.topologies))!=len(self.topologies):raise ValueError("Study partitions and topologies must be distinct")
        if self.components%4:raise ValueError("Fixture size must contain whole four-component islands")
        return self


def wire(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()


def distribution(samples):
    if not samples:raise ValueError("A measured distribution needs actual samples")
    return {"samples_ms":samples,"mean_ms":sum(samples)/len(samples),"p95_ms":sorted(samples)[math.ceil(.95*len(samples))-1]}


def fixture(count,seed,topology):
    if type(count) is not int or not 4<=count<=20000 or count%4 or topology not in {"local_islands","shared_return"}:raise ValueError("Unsupported bounded scope fixture")
    namespace=uuid.uuid5(uuid.NAMESPACE_URL,f"daedalus:scope-study/1:{seed}:{topology}:{count}")
    identity=lambda name:uuid.uuid5(namespace,name)
    width=math.ceil(math.sqrt(count));extent=(width+2)*2_000_000
    top=Layer(identity("top"),0,"F.Cu",LayerKind.COPPER_SIGNAL,copper_thickness_nm=35000)
    core=Layer(identity("core"),1,"FR4",LayerKind.DIELECTRIC,thickness_nm=1530000,dielectric_constant=4.2,material="Explicit synthetic fixture material")
    bottom=Layer(identity("bottom"),2,"B.Cu",LayerKind.COPPER_SIGNAL,copper_thickness_nm=35000)
    pins=tuple(PinDefinition(identity(f"pin:{i}"),str(i),electrical_type=PinElectricalType.PASSIVE,pad_number=str(i)) for i in [1,2])
    pads=tuple(PadDefinition(identity(f"pad:{i}"),str(i),Point2D(-500000 if i==1 else 500000,0),500000,500000,(top.id,),terminal_number=str(i)) for i in [1,2])
    definition=ComponentDefinition(identity("definition"),"resistor",pins,name="Synthetic passive scope fixture")
    footprint=FootprintDefinition(identity("footprint"),"Explicit two-pad fixture",pads)
    board=Board(identity("board"),"Synthetic scope study",Polygon((Point2D(0,0),Point2D(extent,0),Point2D(extent,extent),Point2D(0,extent))),[top,core,bottom],component_definitions=[definition],footprint_definitions=[footprint],thickness_nm=1600000)
    memberships={}
    if topology=="shared_return":memberships[identity("return")]=[]
    for island in range(count//4):
        memberships[identity(f"input:{island}")]=[]
        if topology=="local_islands":memberships[identity(f"output:{island}")]=[]
    for i in range(count):
        position=Point2D((i%width+1)*2_000_000,(i//width+1)*2_000_000)
        component=ComponentInstance(identity(f"component:{i}"),definition.id,footprint.id,f"R{i+1}",position,value="100",definition_version=1,footprint_version=1)
        board.components.append(component)
        nets=[identity(f"input:{i//4}"),identity("return") if topology=="shared_return" else identity(f"output:{i//4}")]
        for pin,pad,net in zip(pins,pads,nets):
            terminal=PadTerminal(identity(f"terminal:{i}:{pin.number}"),component.id,pin.id,pad.id,net,Point2D(position.x+pad.local_position.x,position.y),pad.copper_layer_ids,250000)
            board.terminals.append(terminal);memberships[net].append(terminal.id)
    names={identity("return"):"Explicit shared return"}
    board.nets=[Net(key,names.get(key,f"Fixture net {index}"),tuple(terminals)) for index,(key,terminals) in enumerate(memberships.items())]
    selected=board.components[random.Random(seed).randrange(count)].id
    target=identity("return") if topology=="shared_return" else identity(f"input:{next(i for i,c in enumerate(board.components) if c.id==selected)//4}")
    return board,str(selected),str(target)


def measure_world(study,seed,topology,*,capture=None):
    board,selected,target=fixture(study.components,seed,topology)
    problems=StructuralRule().evaluate(board)
    if problems:raise ValueError("Synthetic fixture failed canonical structural consistency: "+",".join(row.message_code for row in problems))
    payload=to_payload(board);canonical=wire(payload)
    if wire(to_payload(from_payload(payload)))!=canonical:raise ValueError("Canonical fixture failed lossless roundtrip")
    cold=[];projection=None
    for _ in range(study.cold_repeats):
        start=perf_counter_ns();projection=BoardProjection(board);cold.append((perf_counter_ns()-start)/1e6)
    contexts={};warm={};sizes={};serial=[]
    for level in ["L0","L1"]:
        samples=[]
        for _ in range(study.warm_repeats):
            start=perf_counter_ns()
            context=projection.context(request_id="scope-study",session_id="synthetic-no-inference",text="Inspect the selected component and report the declared electrical scope.",selected=[selected],level=level,max_nodes=study.graph_nodes)
            raw=wire(packet(context));samples.append((perf_counter_ns()-start)/1e6)
        contexts[level]=context;warm[level]=distribution(samples);sizes[level]=len(raw)
        if capture:capture(level,raw)
    for _ in range(study.warm_repeats):
        start=perf_counter_ns();raw=wire(to_payload(board));serial.append((perf_counter_ns()-start)/1e6)
    expected={str(row.component_id) for row in board.terminals if str(row.net_id)==target}
    tools=ReadTools(projection,CursorCodec("synthetic-benchmark-cursor-key"),owner_user_id=uuid.uuid5(board.id,"synthetic-owner"))
    cursor=None;seen=[];page_times=[];page_sizes=[];pages=[]
    while True:
        start=perf_counter_ns()
        result=tools.execute(ReadRequest(expected_rev=board.revision,tool="get_net",target=target,cursor=cursor,limit=study.membership_page_size),call_id=f"scope-members-{len(pages)}")
        raw=wire(packet(result));page_times.append((perf_counter_ns()-start)/1e6);page_sizes.append(len(raw))
        if result.status not in {"ok","partial"} or result.data["total_members"]!=len(expected):raise ValueError("Membership page failed declared scope")
        members=result.data["members"];seen.extend(row["uid"] for row in members);pages.append(raw.decode())
        cursor=result.data["next_cursor"]
        if result.data["complete"]:
            if cursor is not None:raise ValueError("Complete membership page has another cursor")
            break
        if not members or not cursor or len(pages)>math.ceil(study.components/study.membership_page_size)+1:raise ValueError("Membership paging made no bounded progress")
    if capture:capture("L2_membership",b"\n".join(page.encode() for page in pages));capture("whole_board",canonical)
    stale=tools.execute(ReadRequest(expected_rev=board.revision+1,tool="get_net",target=target),call_id="stale-control")
    l1=contexts["L1"];nodes=len(l1.components)+len(l1.nets)
    correct={"selected_identity":all(value.query.selected==[selected] for value in contexts.values()),"l0_no_neighborhood":not contexts["L0"].components and not contexts["L0"].nets,
        "graph_node_bound":nodes<=study.graph_nodes,"selected_component_present":selected in {value.uid for value in l1.components},
        "explicit_completeness":(l1.scope.complete and len(l1.components)==4) if topology=="local_islands" else (l1.scope.complete==(study.components+2<=study.graph_nodes) and (l1.scope.complete or "graph_node_limit" in l1.scope.omitted)),
        "membership_exact_once":set(seen)==expected and len(seen)==len(expected),"stale_read_refused":stale.status=="stale_revision" and not stale.evidence,
        "routing_not_inferred":all(json.loads(page)["data"]["routing_status"]=="not_evaluated" for page in pages)}
    cold_stats=distribution(cold);page_stats=distribution(page_times)
    gates={"correctness":all(correct.values()),"cold_projection":cold_stats["p95_ms"]<=study.gates.cold_projection_p95_ms,
        "warm_context":all(value["p95_ms"]<=study.gates.warm_context_p95_ms for value in warm.values()),"membership_latency":page_stats["p95_ms"]<=study.gates.membership_page_p95_ms,
        "l0_payload":sizes["L0"]<=study.gates.l0_max_bytes,"l1_payload":sizes["L1"]<=study.gates.l1_max_bytes,"membership_payload":max(page_sizes)<=study.gates.membership_page_max_bytes}
    return {"seed":seed,"topology":topology,"board_id":str(board.id),"board_sha256":hashlib.sha256(canonical).hexdigest(),"components":len(board.components),"terminals":len(board.terminals),"selected_id":selected,"membership_target_id":target,
        "cold_projection":cold_stats,"warm_context":warm,"whole_board_serialization":distribution(serial),"whole_board_bytes":len(canonical),"context_bytes":sizes,
        "membership":{"pages":len(pages),"members":len(seen),"page_bytes":page_sizes,"latency":page_stats},"correctness":correct,"gates":gates,"passed":all(gates.values())}
