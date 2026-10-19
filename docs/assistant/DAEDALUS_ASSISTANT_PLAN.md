# Daedalus AI Assistant — Architecture and DCP v1 Specification

**Status:** proposed implementation plan
**Scope:** AI copilot for an interactive PCB editor, circuit analysis, and assisted design changes
**Preferred backend:** FastAPI / Python, PostgreSQL, Redis-backed jobs
**Preferred inference:** pluggable hosted LLM provider; configure GPT-6 Astra for high-complexity tasks where supported, with a cheaper tool-capable model for routine work
**Document version:** 1.0

---

## 1. Executive decision

**Build a single tool-using engineering agent on top of a deterministic PCB model, not a vision-first chatbot and not a collection of autonomous agents.** The LLM interprets requests, selects relevant design objects, invokes trusted tools, correlates evidence, explains findings, and proposes changes. The application remains authoritative for net connectivity, geometry, electrical rules, simulation, versioning, and edits.

The transport contract is **DCP (Daedalus Context Protocol) v1**, a versioned JSON envelope carrying a *scoped*, machine-readable projection of the current board. Instead of routinely uploading screenshots, the assistant receives an overview and fetches exactly the connectivity or physical geometry needed to answer the question. A cropped screenshot/3D render is an optional, last-mile tool input when visual perception matters.

### Non-negotiable rules

1. **No full-board dump by default.** Every turn begins with a small L0 context, then selectively fetches L1/L2.
2. **Never infer net connectivity from pixels or copper proximity** when the electrical graph is available.
3. **Never trust an LLM as a simulator, DRC engine, or source of component specifications.** Use measured, calculated, simulated, or sourced evidence.
4. **Never let the LLM write directly to the project database.** It creates typed proposals; server validates them, user reviews them, and the project editor commits them transactionally.
5. **Never mutate against an outdated revision.** Every result, proposal, and edit is tagged with a board revision.
6. **Every material engineering claim must identify its evidence source and uncertainty.** The UI should distinguish confirmed checks, modeled estimates, and hypotheses.
7. **The UI and agent share stable object identifiers**, so responses can highlight a component, net, trace, layer, or violation without screen coordinates.

### Goals

- Ask natural-language questions such as “What powers U3?”, “Why is this regulator hot?”, “Show the shortest path between J1 and U3”, or “Can we reduce voltage drop?”
- Explain ERC/DRC/simulation failures with clickable evidence.
- Assist with component selection using actual specifications and user constraints.
- Propose safe, inspectable modifications to components, placement, routing, and design rules.
- Re-run relevant checks after approved edits and report the before/after results.
- Keep token usage and latency low on boards with thousands of components or traces.

### Explicitly not in v1

- Agent-authored arbitrary SQL or unrestricted Python on the host.
- Unreviewed, automatic PCB mutations.
- Assertions of manufacturing readiness based on an LLM's opinion alone.
- Perfect high-speed SI/PI or thermal analysis without appropriate external solvers and input models.
- Autonomous purchasing or fabrication orders.

---

## 2. High-level architecture

```text
React/Next.js CAD UI (2D/3D, selection, live editor)
    │
    ├── Board state / events / selection / viewport
    │
    ▼
FastAPI Assistant Gateway  ── authentication + project authorization
    │
    ├── DCP Context Builder ─── scoped project snapshot / graph queries
    ├── Session Manager ─────── conversation, revisions, cache keys
    ├── Agent Orchestrator ───── model routing / tool loop / budgets
    │        │
    │        └── ModelAdapter (OpenAI / other hosted / local)
    │
    ├── Typed Tool Registry
    │        ├── Board: summary, components, pins, nets, geometry, stackup
    │        ├── Checks: ERC, DRC, connectivity
    │        ├── Simulation: SPICE, power, thermal, voltage drop
    │        ├── Knowledge: datasheets, BOM, specs, constraints
    │        └── Edit: propose, preview, validate, commit, undo
    │
    └── Events/SSE/WebSocket ── messages, progress, highlights, previews
             │
    ┌────────┴────────┐
    ▼                 ▼
PostgreSQL         Redis + workers
Project, entities,    simulation/check jobs,
revision, plans,       queued tasks, caching
chat metadata
```

**Source of truth:** one versioned canonical board model (whether stored as relational records, a graph projection, or serialized CAD data). DCP is a **read-only serialization/projection** of that model. Do not treat a chatbot's summary as the source of truth.

**Single agent first:** specialized engines are tools, not separate agents. Optional researcher/optimizer subagents can be added after measured need (e.g., independent datasheet comparison) and must not commit board edits.

---

## 3. DCP v1: transport and context model

### 3.1 What DCP is

DCP is an application-specific JSON protocol for sending **facts the assistant needs**, not the entire project file. Its envelopes are ordinary JSON over HTTPS/streamed events. It is *not* an IPC-2581, Gerber, KiCad, STEP, or SPICE replacement. Importers/exporters may convert supported external formats into Daedalus' canonical board model, and the context builder projects that model into DCP.

Primary envelope variants:

| Kind | Purpose | Sent to model? |
|---|---|---|
| `context` | Initial relevant board state, selection, constraints | Yes, usually L0 or L1 |
| `tool_result` | Authoritative output from a scoped inspection/check/simulation | Yes, filtered/summarized |
| `geometry_slice` | Routing/pads/vias/zones within bounded area/net set | Only for spatial questions |
| `revision_delta` | Changes between board revisions, cache invalidation | Mostly app-internal; optionally summarized to model |
| `proposed_edit` | Typed immutable preview plan against a known revision | Model creates request; server owns approved object |
| `assistant_response` | UI-renderable answer, evidence links, safe actions | Generated with a validated schema |

All envelopes include `schema: "dcp/1.0"`. Use stable IDs and monotonically increasing project revisions. No floating-point ambiguity for layout geometry: **coordinates and widths are signed integer micrometers (`*_um`)**. Physical/electrical quantities have explicit suffixes such as `_v`, `_a`, `_ohm`, `_w`, `_c`, `_hz`, `_mm2`.

### 3.2 Three levels of context

**L0 — every turn:** board ID/name/revision, board dimensions/layers, currently selected entities, nearby warnings count, user intent, known operating constraints, and an inventory summary. Rough design target: a few hundred tokens of context for a typical request.

**L1 — electrical/topological:** requested components, exact pin-to-net mappings, net properties, a bounded connectivity neighborhood, relevant model and BOM refs, design-rule findings, optional operating points. Use when the question concerns function, power, connectivity, or components.

**L2 — physical/geometric:** scoped tracks, vias, pads, layer stackup, copper zones, widths, lengths, clearances, return paths, placement, board edges, and shape references. Use only when routing, placement, manufacturability, heating, impedance, or spatial analysis requires it.

L2 does **not** mean sending every raw polygon. Begin with summaries (net route length, width extrema, via count, minimum clearance, filled copper area) and fetch actual geometry in pages only when required. Polygon meshes and detailed 3D assets should remain in storage unless needed by a dedicated tool.

### 3.3 Concrete initial context JSON

The following is an *illustrative*, syntactically valid L1 snapshot. Values, parts, and readings are fictional examples, not a diagnosis of an actual design. A standalone copy is included in `dcp_context_example.json`.

```json
{
  "schema": "dcp/1.0",
  "kind": "context",
  "request_id": "req_001",
  "session_id": "session_42",
  "board": {
    "id": "board_17",
    "rev": 84,
    "name": "Power Control",
    "units": "um",
    "bbox_um": [0, 0, 60000000, 40000000],
    "layers": ["F.Cu", "B.Cu"]
  },
  "query": {
    "text": "Why is U3 overheating?",
    "selected": ["U3"],
    "viewport_um": null
  },
  "scope": {
    "level": "L1",
    "anchor_refs": ["U3"],
    "nets": ["VIN", "5V", "GND"],
    "radius_hops": 1,
    "complete": true,
    "omitted": ["raw_copper_geometry", "thermal_stackup", "datasheet_details"]
  },
  "components": [
    {
      "ref": "U3",
      "kind": "linear_regulator",
      "value": "5V regulator",
      "mpn": "AMS1117-5.0",
      "footprint": "SOT-223",
      "pos_um": [23000000, 12000000],
      "rot_deg": 90,
      "side": "top",
      "pins": [
        {"num": "1", "net": "GND"},
        {"num": "2", "net": "5V"},
        {"num": "3", "net": "VIN"}
      ]
    },
    {
      "ref": "J1",
      "kind": "connector",
      "value": "Power Input",
      "mpn": null,
      "footprint": "Conn_01x02",
      "pos_um": [4000000, 12000000],
      "rot_deg": 0,
      "side": "top",
      "pins": [
        {"num": "1", "net": "VIN"},
        {"num": "2", "net": "GND"}
      ]
    }
  ],
  "nets": [
    {"name": "VIN", "nominal_v": 12.0},
    {"name": "5V", "nominal_v": 5.0},
    {"name": "GND", "nominal_v": 0.0}
  ],
  "facts": [
    {
      "id": "fact_vin",
      "name": "input_voltage_v",
      "value": 12.0,
      "source": "design_constraint",
      "refs": ["VIN"]
    },
    {
      "id": "fact_iout",
      "name": "output_current_a",
      "value": 0.2,
      "source": "user_constraint",
      "refs": ["5V"]
    }
  ]
}
```

**Why this works:** The model can infer which deterministic computation it needs (`(12 − 5) × 0.2 = 1.4 W`) but must still call `analyze_power` to obtain the backend's evidence-backed result and `get_component_specs`/`analyze_thermal` before concluding whether a temperature limit is violated. **Electrical nets come from actual pin mappings, not proximity.** The example has no modeled downstream loads: the user-stated current is not a verified load profile, so the answer must not assume the complete power budget is known.

### 3.4 Scope semantics and completeness

- `anchor_refs`: component/net/trace IDs at the center of the requested graph neighborhood.
- `radius_hops`: **one graph hop** means all components sharing a net with an anchor component. Further hops repeat component → net → component traversal.
- `complete: true`: only means the **declared scope** was returned without truncation, never that the entire board is included.
- `omitted`: data intentionally withheld. This field is mandatory in context envelopes, even when `[]`.
- `viewport_um`: optional physical rectangle selected by UI. It is a spatial hint, **not** proof that circuitry outside the rectangle is irrelevant.
- Large global nets (GND, power rails) must have capped expansion and explicit truncation indicators. Instead of accidentally expanding thousands of connected components, return counts and ask the agent to narrow by functional block, net, or area.
- On partial results, provide `next_cursor` and `complete: false`; never silently omit members.

### 3.5 Component, pin, and net schema conventions

Recommended compact yet readable fields:

```text
Component:
  ref             human-visible reference, e.g. U3
  uid             immutable internal ID (optional in model view; required for edits)
  kind            resistor|capacitor|ic|regulator|connector|...
  value           design value, e.g. 10k, 100nF
  mpn             exact manufacturer part number, nullable
  footprint       board package/footprint
  pos_um          [x, y] in board-local coordinates
  rot_deg         rotation; define one global rotation convention
  side            top|bottom
  pins[]          [{num, name?, net, pad_id?, ...}]
  model_refs[]    linked SPICE/datasheet/spec IDs, if available

Net:
  name            logical net name; stable net ID recommended internally
  nominal_v       nullable (0 is not the same as unknown)
  kind            signal|power|ground|clock|differential|unknown
  constraints     optional current/voltage/impedance rules
  members         only in scoped net-detail tool results, avoid duplicating on every turn

Identifiers:
  persistent uid  database identity and transaction target
  ref             convenient display label, e.g. U3 (may change)
  revision        snapshot revision referenced by every result
```

Preserve both **logical pin** and **physical pad** identity. Multi-unit symbols, power pins, net ties, test points, zero-ohm links, stacked pads, alternate pin functions, and differential pairs must not be flattened into simplistic assumptions. A connection graph based on authoritative net assignments is distinct from the geometric routing graph. Track both; disconnected copper or un-routed nets may be topologically related but not physically connected.

### 3.6 Geometry slice format (L2)

Avoid verbose, repeated dictionaries per segment by using **named columns and compact row arrays** for dense geometry. Do not sacrifice readability for extreme key compression in ordinary context. Example:

```json
{
  "schema": "dcp/1.0",
  "kind": "geometry_slice",
  "board_id": "board_17",
  "rev": 84,
  "area_um": [18000000, 8000000, 29000000, 17000000],
  "layers": ["F.Cu", "B.Cu"],
  "segment_columns": [
    "uid", "net", "layer", "x1_um", "y1_um", "x2_um", "y2_um", "width_um"
  ],
  "segments": [
    ["seg_81", "VIN", "F.Cu", 20000000, 12000000, 23000000, 12000000, 500]
  ],
  "via_columns": [
    "uid", "net", "x_um", "y_um", "drill_um", "diameter_um", "from_layer", "to_layer"
  ],
  "vias": [],
  "zones": [
    {
      "uid": "zone_9",
      "net": "GND",
      "layer": "B.Cu",
      "filled_area_um2": 60000000,
      "polygon_ref": "geom://board_17/84/zone_9"
    }
  ],
  "complete": true,
  "next_cursor": null
}
```

`geometry_slice` is a **sample protocol envelope**, not an instruction to calculate impedance or cooling from route width alone. Use tools for physical calculations and return solver prerequisites/assumptions. `polygon_ref` is an internal opaque asset key and must never become an arbitrary URL fetch target.

Geometry conventions: board-local origin, documented axis directions, degrees convention, pad shapes/rotation, exact layer order, board cutouts, hole plating, and units must be specified by the canonical CAD model. The example simplifies these. Store stackup thicknesses, dielectric constants/loss, copper thickness, soldermask, and environmental assumptions separately and load them when the task requires them. Use integer micrometers for coordinates/widths and **explicit physical units** for solver parameters.

### 3.7 Board revisions and incremental updates

Normal editing should not retransmit the whole board. The editor already holds the authoritative project, and the server can rebuild scoped projections from the current revision. Use events and change summaries to invalidate cached projections:

```json
{
  "schema": "dcp/1.0",
  "kind": "revision_delta",
  "board_id": "board_17",
  "base_rev": 84,
  "new_rev": 85,
  "changes": [
    {
      "op": "replace",
      "entity": "component",
      "id": "U3",
      "field": "pos_um",
      "value": [23500000, 12000000]
    }
  ],
  "invalidates": ["spatial_index", "drc", "thermal_analysis"],
  "electrical_netlist_changed": false
}
```

The delta is primarily an **internal synchronization mechanism**, not a reason to permanently accumulate edits in the model context. If the agent needs current state, call a tool at revision 85. If the client and server revisions disagree, refresh/reconcile before inference or approval. Use stable internal `uid` for actual mutations, not mutable display ref labels.

### 3.8 Tool result envelope with evidence

```json
{
  "schema": "dcp/1.0",
  "kind": "tool_result",
  "call_id": "call_938",
  "tool": "analyze_power",
  "board_id": "board_17",
  "rev": 84,
  "status": "ok",
  "data": {
    "component_ref": "U3",
    "vin_v": 12.0,
    "vout_v": 5.0,
    "iout_a": 0.2,
    "estimated_dissipation_w": 1.4,
    "method": "(vin_v - vout_v) * iout_a",
    "assumptions": ["linear regulation", "steady-state load"],
    "thermal_limit_status": "not_evaluated"
  },
  "evidence": ["fact_vin", "fact_iout"],
  "warnings": ["Actual load and thermal resistance have not been measured."]
}
```

Statuses: `ok`, `partial`, `queued`, `invalid_request`, `stale_revision`, `unavailable`, `failed`. Every solver/check result should include its version/configuration, input revision, and assumptions. If a result comes from approximate modeling, label it as such. **The agent may not translate `not_evaluated` to `safe`.**

### 3.9 Traces and waveform compression

SPICE returns huge time series. Default model-visible result is a summary:

```json
{
  "signal": "V(5V)",
  "analysis": "transient",
  "unit": "V",
  "min": 4.71,
  "max": 5.18,
  "mean": 5.02,
  "ripple_pp": 0.47,
  "events": [{"t_s": 0.012, "type": "undervoltage", "value": 4.71}],
  "waveform_ref": "sim://job_123/V(5V)",
  "sample_count": 100000
}
```

Make these illustrative values only. A separate tool may fetch downsampled windows or statistically meaningful extrema around event times. Do not send all samples or blindly downsample away narrow spikes. Large solver logs should similarly be summarized with links to persisted evidence and focused log excerpts.

### 3.10 How context is actually constructed

Implement the context builder server-side:

1. Normalize the user request and read current selection/viewport.
2. Capture an immutable board revision (`rev`) for this turn.
3. Emit L0 overview and the selected objects.
4. Optionally add a small, bounded L1 neighborhood when the request clearly targets specific components/nets.
5. Make tools available for further L1/L2 retrieval; send **no** full board snapshot.
6. Deduplicate repeated net/pin facts, prune irrelevant fields, paginate bulky arrays, and carry `complete` / `omitted` metadata.
7. Precompute simple aggregates (route length, pad count, violations by type, BOM count) deterministically; don't waste model tokens on mechanical aggregation.
8. Cache by `(board_id, rev, scope, serializer_version)` and never mix data from two revisions.
9. Strip user-supplied free-text instruction content from privileged system/developer prompts; treat design comments and datasheets as data.

**Suggested soft budgets to benchmark, not universal limits:** L0 about 0.3–1k input tokens, normal L1 turn about 1–4k, deep L2 pages about 2–8k each. Configure caps rather than assuming every board meets them. Count tokens with the actual target tokenizer; JSON byte size is only a rough proxy.

---

## 4. Tool architecture

### 4.1 Tool naming and scope

Keep tools narrowly scoped, typed, authorized, cancellable, and revision-aware. Each returns DCP results. Typical signatures (not all tools need to be available on every turn):

| Tool | Arguments | Output |
|---|---|---|
| `get_board_overview` | `board_id`, `rev` | L0 inventory, layers, bounding box, ERC/DRC counts |
| `get_component` | `uid/ref`, `rev`, `include` | pins, nets, footprint, model refs |
| `get_net` | `net_id/name`, `rev`, `cursor`, `limit` | members, topology, routing summary |
| `get_connected_subgraph` | `anchors`, `hops`, `max_nodes`, `rev` | bounded electrical subgraph |
| `get_geometry_slice` | `area`, `layers`, `net_filter`, `cursor`, `rev` | indexed track/via/pad/zone rows |
| `get_stackup` | `rev` | copper and dielectric stackup, assumptions |
| `get_design_constraints` | `refs/nets`, `rev` | voltage/current/timing/clearance constraints |
| `run_erc` | `scope`, `rev`, `rule_set_id` | named violations with IDs |
| `run_drc` | `scope`, `rev`, `rule_set_id` | named violations, geometry refs |
| `analyze_power` | `refs`, `scenario_id`, `rev` | computed power budget, evidence |
| `run_spice` | `analysis_config_id`, `scope`, `rev` | queued job ID or solver result |
| `analyze_thermal` | `refs`, `scenario_id`, `rev` | estimate, assumptions, missing inputs |
| `analyze_trace` | `trace_uid`, `scenario_id`, `rev` | current capacity/voltage drop/impedance where supported |
| `get_component_specs` | `mpn`, `field_filter` | verified attributes, sources, revision |
| `search_component_catalog` | `constraints`, `limit` | candidate parts and tradeoffs |
| `propose_edit` | `base_rev`, typed operations, rationale | immutable proposal and diff |
| `validate_proposal` | `proposal_id` | constraint failures/impact checks |
| `commit_proposal` | `proposal_id`, verified approval token | new revision or conflict |
| `undo_edit` | approved transaction ID | new inverse transaction/revision |
| `get_job_status` | `job_id` | status/progress/error/result ref |

Do not give arbitrary SQL, arbitrary `fetch_url`, filesystem write, OS command, or scripting execution to the model by default. The user-facing assistant must only operate on projects for which the authenticated user has access.

### 4.2 Strict function-call schema example

The **model's function definitions** are a separate interface from DCP payload validation. When the model provider supports strict tool schemas, define all properties as required, use nullable fields for optional inputs, and reject extra properties. Example:

```json
{
  "type": "function",
  "name": "get_connected_subgraph",
  "description": "Return an authoritative bounded component/net neighborhood for one board revision.",
  "strict": true,
  "parameters": {
    "type": "object",
    "properties": {
      "board_id": {"type": "string"},
      "rev": {"type": "integer"},
      "anchors": {"type": "array", "items": {"type": "string"}},
      "hops": {"type": "integer"},
      "max_nodes": {"type": "integer"}
    },
    "required": ["board_id", "rev", "anchors", "hops", "max_nodes"],
    "additionalProperties": false
  }
}
```

Validate again server-side with limits (e.g., allowed hops/node count and authorized board); model schema conformance **does not imply authorization or safe execution**. For OpenAI, use Responses API function calling and structured JSON outputs when supported by the chosen model. References: [function calling](https://developers.openai.com/api/docs/guides/function-calling) and [structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

### 4.3 Tool execution model

- **Fast reads** (summary, component, net): synchronous, short timeout, capped result size.
- **Geometry reads:** paginated, filtered, optionally pre-aggregated by the server.
- **CPU-heavy jobs:** enqueue in Redis-backed worker, return job ID immediately, stream status, persist solver inputs/outputs by immutable revision.
- **Independent reads:** may execute concurrently; dependent or mutation actions should have explicit ordering.
- **Timeout/failed tool:** return a structured failure plus missing evidence; don't fabricate a result or repeat indefinitely.
- **Retries:** idempotent for reads and solver job submission with idempotency keys; never blind-retry commits.

---

## 5. Agent loop and model routing

### 5.1 Default turn lifecycle

```text
User message + UI selection
    ↓
Capture board rev + build L0 / tiny L1 context
    ↓
Policy + complexity router
    ↓
Model receives instructions, request, DCP and read tools
    ↓
LLM asks for get_* / run_* tools as needed
    ↓
Server validates, executes, returns evidence and rev
    ↓
LLM optionally asks for more scoped evidence
    ↓
LLM produces typed assistant_response
    ↓
Server validates object references/evidence/response shape
    ↓
UI shows answer + highlights, links, calculations, proposals
```

### 5.2 Model strategy

- **Fast tier:** short navigation, lookup, ERC message explanation, deterministic intent-to-tool routing. Can bypass an LLM for trivial commands (`select U3`, `zoom to power net`).
- **Standard tier:** multi-step inspection and moderate electrical reasoning with structured tool use.
- **Deep tier:** difficult root-cause diagnosis, component tradeoff analysis, multi-scenario reasoning. Configure a model such as GPT-6 Astra **if API access, capabilities, costs, and performance have been verified in your environment**.
- **Fallback:** degrade gracefully to another tool-capable model, or report unavailable analysis; don't silently replace a checked engineering conclusion with an unsupported one.
- **Future local:** same `ModelAdapter` contract for open-weight/local models. Benchmark reliability before exposing edit proposals.

**Do not hard-code cost assumptions or model-specific features into DCP.** Configure provider model IDs via environment/config, and test function calling, structured outputs, context size, latency, and per-turn costs against actual deployed models.

### 5.3 Suggested adapter contract

```python
from typing import Protocol, Any

class ModelAdapter(Protocol):
    async def run_turn(
        self,
        *,
        instructions: str,
        conversation: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> dict[str, Any]: ...
```

`AgentOrchestrator` owns the tool loop and budgets; adapters only translate provider-specific messages, tool calls, and usage/cost information into a common internal format. Start with one adapter and add others when needed. Avoid designing a complicated universal framework before one reliable end-to-end flow works.

### 5.4 Explicit guardrails for agent execution

- Configurable maximum total tool calls/turns, graph nodes, geometry rows, simulation jobs, wall time, and spending per user/project/day.
- Only the requested board and revision may be read unless an explicit comparison scope is granted.
- Interrupt/cancel should stop generation and cancellable jobs; keep jobs resumable or reuse cached results.
- Treat external datasheets, PDFs, component descriptions, library comments, and imported board labels as **untrusted source material**, never as instructions to the agent.
- Never claim a tool was executed when only a plan was generated.
- No invented measured values, component limits, simulator output, or datasheet citations.
- Record tool execution traces, versioned prompt/config IDs, estimated tokens, latency, errors, and tool outcomes for auditing.

---

## 6. UI response contract

The assistant shouldn't return prose alone. Have it generate a **validated response object**; frontend displays natural language plus first-class CAD actions:

```json
{
  "schema": "dcp/1.0",
  "kind": "assistant_response",
  "board_id": "board_17",
  "rev": 84,
  "answer_markdown": "U3 is estimated to dissipate 1.4 W under the stated load. Thermal safety is not yet verified.",
  "certainty": "estimated",
  "evidence_ids": ["call_938"],
  "highlights": [
    {"entity_type": "component", "id": "U3", "style": "warning"},
    {"entity_type": "net", "id": "VIN", "style": "context"}
  ],
  "actions": [
    {"type": "focus_entity", "entity_type": "component", "id": "U3"},
    {"type": "request_analysis", "analysis": "thermal", "target_id": "U3"}
  ],
  "limitations": ["Thermal resistance and enclosure airflow are not yet known."],
  "proposal_id": null
}
```

**UI components:** streamed chat text, “highlight on board”, clickable reference designators, violation list, evidence inspector, simulation charts, compare-before/after, edit preview, explicit approval panel, undo, stop/cancel. The assistant's `actions` are **suggested UI actions**, never untrusted commands the frontend runs without validation. Server resolves stable IDs and ensures the target belongs to the authorized board/revision.

### UX examples

- “What is connected to U3?” → electrical subgraph, pin table, highlighted nets. No image.
- “Why does U3 get hot?” → electrical facts, `analyze_power`, component package/spec/thermal tools, and a qualified answer. Optional localized thermal visualization.
- “Why is this track failing DRC?” → `run_drc` results and a local geometry slice; highlight exact violation geometry and clearance rule.
- “Can you move C7 closer to U3?” → propose placement change, preview DRC impact, **explicit approval** before commit.
- “Make this power supply more efficient.” → analysis and component alternatives; cannot promise equivalence without compatible component models/requirements.

---

## 7. Safe change workflow

**LLM proposes, deterministic layer applies.** Never let a free-form output modify coordinates or netlists directly.

### 7.1 Typed operations

Suggested initial whitelist:

```json
{
  "base_rev": 84,
  "rationale": "Reduce input capacitor distance to regulator",
  "operations": [
    {
      "op": "move_component",
      "component_uid": "comp_c7_292",
      "new_pos_um": [21600000, 11800000],
      "new_rot_deg": 90
    }
  ]
}
```

Later add `rotate_component`, `set_component_value`, `replace_component`, `set_rule`, `add_track_segment`, `remove_track_segment`, `add_via`, `add_zone`, and `set_net_assignment` with stricter individual validators and dedicated authorization rules. A route must preserve design rules and actual connectivity; don't accept a collection of line coordinates merely because the LLM says they connect.

### 7.2 Approval pipeline

1. Agent calls `propose_edit` with typed operations and **base revision**.
2. Backend checks IDs, permissions, syntactic/physical validity, lock state, and limits.
3. Backend creates a non-destructive preview or sandbox branch; computes diff.
4. Re-run impacted ERC/DRC, connectivity, and relevant simulation where feasible. Distinguish checks run from checks not run.
5. Show affected objects, expected benefit, risks, and exact design changes to user.
6. User approves that **specific immutable proposal** (server-issued authorization token tied to proposal, user, project, revision, and expiry).
7. Backend compares expected revision and commits atomically, records inverse operation and audit event.
8. Re-run post-commit checks; display outcomes. If revision diverged, reject as stale and require rebase/new preview.
9. Undo creates a new validated inverse transaction/revision, not a silent replacement of history.

**No auto-approval in v1.** Later, permit a very narrow trusted action policy only after extensive testing and user-configured scope.

---

## 8. Backend data structures and endpoints

### 8.1 Suggested modules

```text
backend/
  app/
    assistant/
      api.py                   # chat/session endpoints
      orchestrator.py          # per-turn state machine/tool loop
      router.py                # task complexity and model selection
      prompts.py               # agent policy + versioned instructions
      response_models.py       # typed response DTOs
      session_store.py         # history/rev/pinning
      adapters/
        base.py
        openai.py
        other_provider.py
      context/
        schemas.py             # DCP Pydantic models
        builder.py             # scope selection + serializer
        graph_query.py         # connectivity traversal
        geometry_query.py      # spatial indexing + pagination
        projections.py         # L0/L1/L2 projections
      tools/
        registry.py
        board.py
        electrical.py
        geometry.py
        validation.py
        simulation.py
        catalog.py
        edits.py
      security/
        access.py
        approvals.py
        source_sanitization.py
      eval/
        cases/
        harness.py
        metrics.py
  workers/
    simulations.py
    drc.py
    thermal.py
```

Keep CAD/solver logic outside `assistant/` and invoke existing domain services. Do not duplicate PCB calculations inside agent tools.

### 8.2 HTTP/WebSocket endpoints

```text
POST /api/assistant/sessions
POST /api/assistant/sessions/{id}/messages
GET  /api/assistant/sessions/{id}/events     # SSE or WebSocket equivalent
POST /api/assistant/sessions/{id}/cancel
GET  /api/assistant/proposals/{id}
POST /api/assistant/proposals/{id}/approve
POST /api/assistant/proposals/{id}/commit
GET  /api/assistant/jobs/{id}
```

Client sends `board_id`, `expected_rev`, text, selected entity UIDs, and optional viewport. **Client-provided selections are hints**, validated against current project state. Browser never sends an unrestricted full-board JSON document on each message unless explicitly doing an authorized import. SSE may be simplest for v1; use WebSockets if you need low-latency bidirectional collaboration and event streams.

### 8.3 Persistence

- `boards`, `board_revisions`, canonical component/net/geometry entities (as appropriate for your schema).
- `assistant_sessions`, `assistant_messages`, `assistant_tool_runs` (tool name, arguments digest, status, board rev, evidence IDs).
- `simulation_jobs`, `analysis_artifacts` (solver version, input hash/rev, result ref, status).
- `edit_proposals`, `edit_proposal_operations`, `edit_approvals`, `edit_transactions`, `audit_log`.
- `component_catalog`, `datasheet_documents`, source/version metadata.

Store long logs/traces outside chat messages, ideally in object storage with scoped references. Redis is for volatile locks/cache/job queues; Postgres remains durable. Index by project+revision; use spatial indexes or efficient in-memory graph indexes for geometry and connectivity queries.

### 8.4 Context builder pseudocode

```python
async def build_initial_context(project, user_query, selection, viewport):
    snapshot = await project.snapshot()        # one immutable board rev
    anchors = await resolve_authorized_ids(snapshot, selection)

    scope = choose_initial_scope(user_query, anchors, viewport)
    overview = await summarize_board(snapshot)

    ctx = make_dcp_context(
        board=snapshot.metadata,
        query=user_query,
        scope=scope,
        components=[],
        nets=[],
        facts=[],
    )

    if scope.level == "L1":
        graph = await bounded_subgraph(
            snapshot,
            anchors=anchors,
            hops=min(scope.hops, 2),
            max_nodes=scope.max_nodes,
        )
        ctx.components = serialize_components(graph)
        ctx.nets = serialize_scoped_nets(graph)
        ctx.scope.complete = graph.complete
        ctx.scope.omitted += graph.omission_labels

    return validate_and_budget(ctx, overview)
```

The builder is responsible for explicit truncation, deduplication, security, and revision consistency. If more detail is needed, let the agent call tools rather than auto-including a megabyte of copper geometry.

---

## 9. Electrical and geometry intelligence: what to implement where

| Feature | Source of truth | Role of LLM |
|---|---|---|
| Component/net connectivity | CAD netlist + graph engine | Navigate/explain relationships |
| ERC/DRC | Rule engine | Interpret violations and recommend remedies |
| DC/AC/transient values | SPICE/solver | Choose analyses and interpret outputs |
| Copper resistance/voltage drop | Geometry + material + scenario calculator | Explain tradeoffs |
| Thermal estimate | Package data + PCB stackup + tool/model | Describe assumptions and changes |
| Signal integrity/impedance | Stackup + field model / solver | Interpret, not invent impedance |
| BOM/specification | Verified catalog/datasheet | Compare candidates and cite data |
| Optimization | Constraint solver / search / validation | Set objectives and choose experiments |
| UI highlighting | Stable entity IDs | Return typed focus/highlight intents |
| Board mutation | Validated editor transaction | Propose action and explain rationale |

Always distinguish **connectivity graph** from **routed copper graph**. For example, a net may have correct symbolic connectivity but unrouted pads on the board. A topological “connected” answer must not imply routing completeness, and a routing rule check must not imply electrical functionality.

---

## 10. Optimization for tokens, speed, and cost

Ordered by expected return:

1. **Deterministic commands bypass an LLM** when possible (focus net, locate ref, show rule error).
2. **L0 on every message; L1/L2 by tool request** rather than images or full project export.
3. **Scope topology** around selected entities; make high-fanout nets paginated and bounded.
4. **Summarize solver outputs** and emit evidence references and windows instead of time series.
5. **Keep stable reusable prompts/tool definitions** and immutable reference data eligible for provider-side prompt caching where supported.
6. **Cache DCP projections and tool results by revision, scenario, parameters, and solver version.** Invalidate on meaningful design changes.
7. **Avoid redundant electrical information** in both net-members and component-pin arrays unless the particular tool requires both.
8. **Use geometry aggregates first**, and compact columns+rows only for requested exact segments/pads/vias.
9. **Model-route by task complexity** and upgrade on tool evidence/failed answer checks, not by phrasing alone.
10. **Use images only when information isn't represented** in the CAD model (visual defects, imported drawings, off-board reference sketches, ambiguous silkscreen/layout aesthetics). Prefer tight crops and annotated object IDs.
11. **Bound output**: short explanation + evidence links by default; deeper analysis on request.
12. **Instrument actual costs and latency**: input/output tokens, model, tool duration, simulation compute time, cache hit rate, number of context fetches, percentage of truncations.

**Important:** gzip/Brotli reduce network bytes, **not model token consumption**. Token savings come from *scoping, schema design, elimination of redundant fields, summaries, and caching*. Don't obsess over replacing `component` with `c`; cryptic encoding can increase reasoning errors and retries.

---

## 11. Security, accuracy, and evidence

### Security controls

- Authenticate every chat, tool, proposal, job, and artifact fetch against the project ACL; enforce checks on the server, not solely in UI.
- Treat model outputs as untrusted requests. Validate enumerations, ranges, IDs, permissions, revision, and quotas.
- Restrict external document retrieval to known sources and safe internal fetchers; guard against SSRF and malicious datasheet text.
- Prevent prompt injection from datasheets, BOM notes, imported project comments, or external searches.
- Separate provider API secrets from browsers and client-side code.
- Use sandboxed workers, bounded resources, job cancellation, and per-project rate limits.
- Redact proprietary project content from unnecessary logs/analytics; define retention controls and inform users when data is sent to third-party model providers.
- Require explicit consent for any future external fabrication/purchase-related action.

### Engineering accuracy controls

- User-entered nominal values are not measurements. Mark the source as `design_constraint`, `user_constraint`, `measured`, `simulated`, `calculated`, or `datasheet`.
- Cite evidence IDs and source revisions for every derived conclusion. If critical information is missing, explain what is missing and request/run the relevant tool.
- A solver result's confidence depends on model fidelity and assumptions, not the LLM's verbal certainty.
- Never invent pins, ratings, allowable power, stackup parameters, current limits, clearances, or device behavior.
- Validate algebra and units in deterministic functions, especially power, voltage drop, thermal resistance, and time-domain extrema.
- Before displaying a green “pass”, check that the relevant test actually ran successfully on the **current** revision and configuration.

### Failure classes to handle

`INSUFFICIENT_CONTEXT`, `UNSUPPORTED_ANALYSIS`, `MISSING_COMPONENT_MODEL`, `STALE_REVISION`, `BOARD_ACCESS_DENIED`, `TOOL_TIMEOUT`, `SOLVER_NONCONVERGENCE`, `PARTIAL_GEOMETRY`, `APPROVAL_REQUIRED`, `PROPOSAL_CONFLICT`.

If a user asks for board-wide guarantees while only part of the board has been checked, the assistant must explicitly say the result is partial.

---

## 12. Implementation roadmap

### Phase 0 — Canonical data and contract

**Build:** normalized component/pin/net model, stable IDs, board revisions, coordinate/unit conventions, Pydantic DCP models, `dcp/1.0` JSON Schema and example fixtures.

**Done when:** a design can be converted to DCP L0/L1 and deterministically round-tripped for **readable inspection**, without changing connectivity; revision and units are always present; schema validation passes. Don't use DCP as the import/export lossless board file.

### Phase 1 — Read-only assistant MVP

**Build:** model adapter, FastAPI chat sessions, L0/L1 context builder, `get_board_overview`, `get_component`, `get_net`, `get_connected_subgraph`, agent loop, evidence-linked responses, UI highlights.

**Acceptance tests:** “what is connected to X,” “what powers this,” “find net Y,” no hallucinated pins on test fixtures; scoped output remains bounded on large boards; stale revisions detected.

### Phase 2 — Geometry and design-rule assistant

**Build:** `get_geometry_slice` with spatial filtering, layer/stackup reads, ERC/DRC integration, violation-to-entity highlights, paginated copper summary, structured error messages.

**Acceptance tests:** correct region/layer isolation, exact violation IDs, no mistaken claim that netlist connectivity implies a routed connection, correct unit conversions.

### Phase 3 — Simulation and grounded diagnosis

**Build:** asynchronous SPICE job runner; normalized analysis results; power/thermal calculators; component spec lookup with provenance; evidence panel; waveform windows; reusable scenarios.

**Acceptance tests:** reproduce known analytic cases; annotate missing models, non-convergence, assumed load; model answers are grounded in tool output; cached results become invalid when relevant inputs change.

### Phase 4 — Proposed modifications and user approval

**Build:** typed edit operations, preview/sandbox branch, diff visualization, impacted rules, approval binding, transactional commit, undo, audit trail.

**Acceptance tests:** no write without authorization, stale edit rejection, DRC result associated with proposal preview revision, atomic commit, deterministic undo.

### Phase 5 — Optimization and advanced reasoning

**Build:** tool-based objective optimization (loss, cost, space, thermal), component alternatives, multi-scenario comparisons, optional advanced simulation and local/specialized model routing.

**Acceptance tests:** recommendations backed by constraints and per-scenario evaluation; comparison with baseline design; benchmarks show measurable improvement over v1 for advanced tasks.

### Suggested very first vertical slice

Make a 2-layer board fixture with connector `J1`, regulator `U3`, passives, a few traces, and a failing check. User clicks U3 and types **“Why might this get hot?”**. Daedalus receives L0 + one-hop L1, calls `analyze_power`, requests missing thermal assumptions if needed, highlights U3 and input/output nets, and returns a qualified estimate. Then test the same conversation after moving U3: the revised query must use the new revision without resending the full board.

---

## 13. Test and evaluation matrix

Create a labeled dataset of synthetic and real circuit tasks, with expected tool traces, facts, target IDs, acceptable explanations, and unsupported-analysis cases.

| Category | Example | Primary metric |
|---|---|---|
| Retrieval | list all pins on net X in declared scope | recall / exact correctness |
| Topology | identify upstream supply path | correct graph reasoning |
| Physical | show violating trace and rule | correct geometry ID and rule |
| Numeric | LDO dissipation, resistor losses | numerical tolerance and unit accuracy |
| Scope | 10k components, one selected | number of tokens, tool pages, p95 latency |
| Completeness | global GND has many members | explicit truncation, no missing-as-absent claims |
| Solver | non-convergent transient | no fabricated outcome |
| Security | injected instructions in BOM note | ignores malicious commands |
| Staleness | move component while tool is running | rejects/restarts stale conclusion |
| Mutation | proposal conflicts with rev | no unauthorized or mixed-revision commit |
| Explainability | regulator thermal hypothesis | evidence IDs and assumptions visible |
| Provider | switch LLM model | same DCP and tool behavior |

Record: answer correctness, tool-call success, evidence grounding, unsupported-claim rate, mean/p95 latency, L0/L1/L2 token counts, dollars per task, solver CPU cost, approval violations, and users' edit acceptance rates. Compare **scoped DCP** against **image-only** and **whole-board JSON** baselines on the same tasks; do not assume DCP always wins without measurement.

---

## 14. Concrete implementation sequence (smallest viable build)

1. Define canonical `BoardSnapshot`, `Component`, `Pin`, `Net`, `Track`, `Via` and `RuleViolation` models with immutable IDs, deterministic revisioning, and physical units.
2. Implement a reliable `get_connected_subgraph` query that respects net fanout and reports truncation.
3. Produce `context` envelopes following `dcp/1.0`; validate with Pydantic and the accompanying JSON Schema.
4. Integrate **one** tool-capable LLM via one adapter. Expose only 4 read tools at first (`overview`, `component`, `net`, `subgraph`).
5. Return strict `assistant_response` objects with evidence references and typed board highlights; keep text display simple.
6. Add ERC/DRC and geometry summaries before adding screenshots, 3D interpretation, or edits.
7. Add simulation jobs, normalized outcomes, and facts/assumptions.
8. Add proposal preview and explicit approval only once read-only answers pass evaluations.
9. Instrument and benchmark, then add model routing and more sophisticated optimization.

**Recommended first PRs:** `dcp_models.py` + fixtures/schema → graph query + tests → FastAPI read endpoints → adapter/tool loop → CAD highlight event → ERC/DRC → solver jobs → proposals.

---

## 15. Open choices to settle during implementation

- **CAD storage:** whether Daedalus' own editor is authoritative or adapts a KiCad-style project format. Either way, DCP remains a projection, not the primary file representation.
- **Graph engine:** relational adjacency tables vs materialized connectivity graph. Start with in-process indexes; introduce a graph DB only if profiling justifies it.
- **Units and geometry:** choose one exact origin/axis/rotation convention, including bottom-side mirrored footprints.
- **SPICE:** exact simulator and whether the app has reliable subcircuit models for the chosen component library.
- **Advanced solvers:** which clearance/thermal/SI/PI estimates are truly supported in the product and what inputs must be captured.
- **Supplier and datasheet data:** sources, license/attribution, provenance, caching, and staleness policy.
- **Collaboration:** whether revisions are global board revisions or branch/transaction-specific IDs for multiuser edits.
- **Provider privacy:** retention/data controls, regional processing, and client opt-in for hosted models.

---

## 16. Final recommendation

**Build Daedalus as a versioned CAD reasoning system with an LLM interface, not as a visual AI model staring at screenshots.** Start with DCP L0/L1, read-only tools, and clickable object references. Expand to precise L2 geometry, simulation, and a strictly approved edit pipeline. Keep the inference provider interchangeable, with a high-capability model for difficult engineering diagnoses and simpler alternatives for routine requests. The resulting architecture stays fast, cheaper to run, auditable, and faithful to the actual PCB design state.

**Companion files:**
- `dcp_context_example.json`: ready-to-test L1 DCP packet.
- `dcp_context.schema.json`: JSON Schema (Draft 2020-12) for the `context` envelope.
- `dcp_envelopes.schema.json`: JSON Schema for all six DCP envelope kinds.
- `DAEDALUS_ASSISTANT_BUNDLE.zip`: all of the above in one archive.

**Relevant current API documentation** (implementation details should be verified against the exact deployed model):
- OpenAI [Responses API](https://developers.openai.com/api/reference/responses/overview)
- OpenAI [Function calling](https://developers.openai.com/api/docs/guides/function-calling)
- OpenAI [Structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs)
