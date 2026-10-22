# DCP implementation conventions

The editor's saved canonical board and PostgreSQL revision records are authoritative. `server/assistant/context.py` creates a private copy for each projection; inference receives a bounded DCP projection, not the canonical document.

## Geometry and identity

- Canonical positions, widths and clearances use integer nanometers. DCP coordinate/width fields use integer micrometers, rounded to nearest with ties away from zero. Read projections explicitly omit canonical submicrometer precision; editor commands retain the original nanometer coordinates.
- The editor uses positive X to the right and positive Y down. Positive component rotation is clockwise on screen. Bottom-side local X is mirrored before applying component rotation. The board outline can have a nonzero or negative origin; imports retain their canonical coordinates.
- `board.id` and `component.uid` are canonical immutable UUIDs. References such as R1 are display names and lookup conveniences. Unknown or ambiguous names are rejected. Mutation targets use immutable identities.
- A DCP pin's `pad_id` identifies its physical placed terminal. Logical pins that connect to multiple pads retain every physical mapping. Geometry pad details also carry the logical pin and footprint-pad definition IDs. Unassigned pins have an empty net name; they do not become ground by convention.
- Logical connectivity is derived from terminal net assignments, independently of routed copper. One graph hop expands component → net → neighboring component. Expansion is capped and incomplete results declare their omissions. Complete net membership is available through signed, scoped pagination.
- Geometry rows identify canonical traces/vias; a trace with multiple segments can occur in multiple segment rows. Geometry queries filter actual copper intersections and layer spans. Zones report derived fill areas rather than treating outline area as filled copper.
- Pad polygon payloads are explicitly labeled in millimeters. Dense segment/via rows use the named DCP micrometer columns. A returned primitive can extend beyond its query rectangle; the query selects intersecting complete primitives.

The original illustrative packet used nanometer-sized values in fields labeled `*_um`. The plan and standalone example now describe a 60 × 40 mm board as `[0, 0, 60000, 40000]` micrometers. The example's electrical values remain illustrative, not measurements or diagnostics of a real project.

## Context and evidence

Every turn captures one immutable saved revision. L0 contains metadata, selection and explicit omissions; component pins and copper are fetched through bounded tools. Unknown nominal voltages remain null, including nets with names that suggest power or ground. A zero-valued fact remains distinct from unknown.

The JSON schemas describe wire shape. Pydantic and service validators additionally check action targets, authorized IDs, bounded scopes, provider evidence references and revision consistency. Each UI action has required target fields in both the Pydantic models and companion envelope schema. Only actual tool results from the current turn can support its answer.

Saved-board revision changes are reported in the conversation event stream. These notifications use sequence zero and do not change the durable conversation replay cursor. The UI retains historical answers but disables board actions for earlier revisions or an unsaved draft. Refreshing with a local draft enters the editor's existing conflict workflow.

Opaque `geom://` references are internal asset identities, never arbitrary remote fetch URLs. External source retrieval and analysis artifacts must go through their own authorized services. Provider-specific message formats, keys and native reasoning context do not enter DCP.

## Inventory search and routing aggregates

Both tools use the existing authenticated `POST /assistant/boards/{board_id}/tools` read gateway with `expected_rev`. They also run through the normal inference tool loop: `search_components` is in navigation and `get_routing_summary` is in geometry. Results are persisted as ordinary revision-bound evidence when invoked in a turn. No model or external account is needed to compute either result.

`search_components` accepts a literal `query` (up to 200 characters), optional exact `component_kind`, `side` (`top`/`bottom`), strict boolean `fitted`, and `nets` (any of up to 100 net UIDs or unique names). Unicode case folding applies to query/kind matching. Every whitespace-separated term must occur in at least one reference, value, kind, MPN, manufacturer, library name/description or footprint field; this is not semantic search or specification verification. Empty query lists the filtered inventory. Results sort by full reference and stable UID, retain duplicate references, and report total matches. Metadata is shortened to 128 characters with explicit `truncated_fields`; pins, full descriptions and models are omitted. Exact component/pin reads use returned UIDs rather than guessing from shortened or ambiguous labels.

`get_routing_summary` requires one exact net `target`, optional enabled copper `layers` (UIDs or unambiguous names; empty means all enabled copper), and optional positive-area integer-micrometer `area_um`. It reports exact canonical width extrema in nanometers and calculated centerline length in millimeters. Region queries clip centerlines, rather than summing whole intersecting segments. Declared overlapping segments count separately. Pad/via counts select centers inside the closed region; physical pad terminals remain separate even when sharing one logical pin. Unique-object totals span all selected layers, independently of the paged layer rows. A through via appearing on two layers counts once in totals.

Zone area uses the existing derived-fill engine, including clearances, keepouts, cutouts and minimum-thickness processing. Fill polygons are unioned per layer to avoid double counting overlapping same-net zones; region queries measure the clipped union. Area totals sum distinct physical layers. A zone outline or keepout alone contributes no filled copper. These geometric measurements explicitly leave `routing_status` as `not_evaluated`; they do not establish connectivity, minimum clearance, impedance or safe current.

Both tools cap pages by serialized bytes including scope metadata, at most 50 inventory rows or 20 layer rows. `complete` concerns pagination; routing totals still cover the full requested scope. Signed expiring cursors bind a hash of every normalized filter, board, revision, tool and requested limit, keeping even large Unicode/multi-net query cursors within the public length limit. Cross-scope, stale or altered cursors fail without returning an unrelated page. Ownership, request limits and the unchanged per-turn byte/token/time budgets still apply.
