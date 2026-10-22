# Revision-bound engineering analysis

Operating scenarios are immutable user assertions bound to a saved board revision. The editor's Operating scenarios dialog accepts component/trace operating points with explicit units and source notes, reviews them before saving, and inspects saved values. Saving pending board edits precedes scenario creation. A later board revision needs a newly saved scenario; it never silently inherits old operating assumptions. Duplicate identical input reuses the same scenario ID.

The authenticated scenario API checks board ownership, revision and fitted component/trace identities. There are at most 100 scenarios per revision and 200 component plus 200 trace operating points per scenario. The exact scenario-creation route accepts up to 8 MiB in both browser gateway and API, accommodating bounded explicit SPICE model sets. Other assistant POST bodies retain the 128 KiB cap. Discovery snapshots contain only scenario metadata; the selected full input loads on demand rather than loading all models into each turn. The agent may list/select saved scenarios and analyze them; it has no scenario-creation tool. User-entered notes, including quoted datasheets or URLs, remain unverified data.

Implemented calculations (`scenario-calculators/1`):

- Linear regulator steady-state dissipation: `(Vin − Vout) × Iout + Vin × Iground`. This requires explicit nonnegative operating currents and `Vin >= Vout >= 0`. It does not evaluate dropout, reverse operation, switching losses or startup.
- Resistor dissipation: `I²R`, using explicit resistance and signed current.
- Specified component dissipation: user-supplied watts, explicitly labeled as supplied rather than solved.
- Junction temperature estimate: `Tambient + Pdissipation × thetaJA`. Applicability conditions are required. Theta-JA depends on the system and board; this is not a spatial or transient thermal solution. See TI's [Semiconductor and IC Package Thermal Metrics, SPRA953D](https://www.ti.com/lit/an/spra953d/spra953d.pdf). User thresholds are scenario thresholds, not verified device maximum ratings. Device thermal-limit status stays `not_evaluated` until verified specification binding exists.
- Trace series resistance: `rho × length / (width × thickness)`, followed by signed `I × R` voltage drop and `I²R` dissipation. Length and width come from canonical nanometer geometry; copper thickness comes from the explicit scenario override or saved copper stackup. Resistivity at the stated conductor temperature is required; no copper/material constant is silently substituted. Disconnected, unordered or self-intersecting paths are unsupported. Safe-current capacity and controlled impedance stay `not_evaluated`.

Missing inputs produce structured `insufficient_inputs` results, not numeric substitutes. Results record the scenario SHA-256, engine version, input provenance, formulas and limitations. Model tool results are persisted with the normal revision-bound conversation evidence. These scoped component estimates do not establish a complete board power budget.

Waveform windows compute sample min/max, sample-weighted mean/RMS, first/last values from full window samples. Their bounded views retain actual endpoint samples and per-bucket extrema of both polarities. Downsampled points never feed calculations. Signal IDs retain pinned canonical names, the circuit reference and source-current direction in artifact/summary/window metadata; these labels are data and never enter executable SPICE text. Array order and equal values do not establish signal identity. Historical results without labels require an explicit ID lookup. Adaptive solver steps mean sample-weighted statistics are not time integrals. AC views distinguish real, imaginary, magnitude and wrapped phase; zero-amplitude phase is undefined and remains a gap. Circular phase means are not fabricated. The editor Analyses dialog displays actual bounded windows and full-sample statistics, with accessible sample tables and full artifact downloads. Wrapped phase uses unconnected points and reports undefined samples explicitly.

The SPICE engine implementation uses explicit `spice/1` model bindings to canonical component and logical-pin IDs. It generates primitive statements from validated numeric fields, never from board value/reference strings or arbitrary SPICE text. Whole-board coverage requires every fitted device to have a model or an explicit exclusion. Subcircuit scope requires explicit boundary assumptions and reports absent external loading. Unsupported multi-pin device models require additional model support rather than substitution by a guessed two-pin model.

The engine supports operating point, independent-source DC sweep, AC and transient analysis, with waveform inputs and explicit reference nets. See the [ngspice manual](https://ngspice.sourceforge.io/docs/ngspice-manual.pdf) for solver semantics. The runner disables user startup files, uses fixed temporary filenames and a minimal child environment, enforces wall/CPU/address-space/file limits, and kills its process group on cancellation. ASCII output is normalized with strict signal identity, units, finite sample and dimension checks. The unused imaginary frequency slot in complex raw files is discarded; it is not an engineering quantity. Provenance includes executable, engine-source and netlist SHA-256, solver version, actual wall time and limits.

Jobs live in PostgreSQL; Redis wakes a separate solver worker. API submissions are idempotent by owner/request UUID, require a matching saved scenario/revision, and reserve compute for bounded attempts. Daily reservations and active-job limits serialize across the user's projects. Default reservation is 64 wall-time seconds (two attempts of 30 seconds plus cleanup allowance); only measured duration rounded up plus explicitly uncertain attempt bounds is charged to this quota. Uncertain seconds never masquerade as measured compute time. Cancellation, attempt counters and leases fence late completions. A crashed pure-compute attempt may retry within its original reservation. Cascading deletion releases outstanding reservations atomically.

Completed normalized artifacts are immutable gzip/JSON with integrity and revision/input bindings. PostgreSQL stages the complete bounded payload before the job completes; a durable outbox uploads it to private S3-compatible storage and clears the staging bytes only after success. Storage outages retain the payload and apply project backpressure. Authenticated summary/window/download endpoints serve staged or archived data. Reads have byte, decompression, point and concurrency bounds, including cleanup on client disconnect. Missing/corrupt objects become unavailable to cache lookup, so an explicit rerun regenerates them through the real solver. Cache identity includes revision, scenario, analysis, solver binary/source identity and limits. Large arrays never enter default chat evidence.

Authenticated API:

- `POST /assistant/boards/{board_id}/analyses`: `client_request_id`, `expected_rev`, `scenario_id`, and `run.analysis`.
- `GET /assistant/boards/{board_id}/analyses`: bounded metadata history, optional `rev`, `before` and `limit`.
- `GET /assistant/analyses/{job_id}` and `/events`: persisted summary/state and ordered audit events.
- `POST /assistant/analyses/{job_id}/cancel`: pending/running cancellation.
- `POST /assistant/analyses/{job_id}/window`: explicit signal ID, bounds, point limit and representation.
- `GET /assistant/analyses/{job_id}/artifact`: owned full gzip artifact download.

Worker settings are in `server/.env.example`. The controller re-execs with analysis/database/queue settings, excluding inference and auth signing keys, then launches a further reduced-environment solver child. `ASSISTANT_ANALYSIS_DATABASE_URL` can select a separate database role. Docker runs this worker without added capabilities, with a read-only root, bounded scratch space, CPU, memory and PIDs.

The model loop exposes `run_spice`, `get_analysis`, `list_analyses` and `get_waveform_window`. Owner, board, immutable revision and parent turn come from server state, never model arguments. Submission IDs derive from the durable message and recorded call ID, with a configured per-turn submission budget (`ASSISTANT_MAX_ANALYSIS_JOBS`, default 2). Status reads can wait up to 10 seconds with cancellation checks, releasing their database session between polls. Completed summaries and at most 500 waveform points can enter tool evidence; full artifacts and solver logs cannot. Pending jobs carry `queued` status, never simulated numbers. Failed/missing jobs are explicit unsuccessful evidence. Calculator and simulation assumptions remain unverified user inputs.

The browser gateway permits only the exact owned analysis routes. Analysis audit events remain paginated JSON; conversation events use SSE. Full gzip downloads stream through the authenticated gateway with fixed safe filenames. The SPICE model-binding form and analysis/chart UI remain open under A06; this API and tool integration does not complete their editor workflow.

Real engine check (owned fixtures, no credentials required):

```powershell
docker build --target analysis-worker -t pcb-analysis-worker ./server
docker run --rm --network none --memory 768m --cpus 1 --pids-limit 64 --cap-drop ALL --security-opt no-new-privileges --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m pcb-analysis-worker .venv/bin/python tools/verify_spice_engine.py
```


The editor SPICE scenarios dialog binds explicit R/C/L and independent V/I source parameters to canonical logical pins. It supports DC, pulse and sine excitations, explicit whole-board/subcircuit coverage, exclusions, reference nets and observations. It requires source/assumption notes and never parses nominal board values into models. Search and review views are bounded. Loading a combined operating/SPICE case for review preserves its calculator inputs when saving a new immutable case. In-memory drafts survive closing the dialog, and are discarded when the assistant tab/page closes.

The Analyses dialog submits OP/DC/AC/transient jobs, polls active jobs while visible, requests cancellation, displays persisted history/audit/provenance and downloads full private artifacts. Submission retries preserve their request identity after ambiguous transport failures. Waveform reads are bound to the selected job and actual signal; changing jobs cannot reuse a prior window query. Charts honor requested axis bounds, use logarithmic frequency axes, preserve full-sample summaries and expose keyboard-scrollable axes on narrow screens.

Failed native solver attempts retain a private `solver_diagnostics` audit event when output capture is available. The event and terminal/retry state commit in one fenced transaction. Its attempt, error code and immutable input SHA identify the failed execution; it never creates a successful result or waveform artifact. Cancelled/superseded attempts cannot append a failure diagnostic. Existing authenticated job/event ownership checks, rate limits and cascade deletion apply. Logs are not placed in public storage, ordinary history summaries, telemetry or inference context.

The `solver-diagnostic/1` payload is defined by `solver_diagnostic.schema.json` and additionally checked by server UTF-8 byte validators. It retains at most 8 KiB from each stdout/stderr stream and at most 16 KiB of combined decoded text, explicitly reporting truncation, original output byte counts, missing output and process return code. Capture occurs after child-process cleanup and before private temporary files are removed, including wall-limit failures. Up to 50 exact generated node/device symbols mentioned in the retained text map to canonical net/component IDs; omitted binding counts remain explicit. Solver executable, engine and netlist hashes bind provenance, and version text is separately byte bounded. These are diagnostic observations, not inferred causes or verified engineering results. The Analyses audit trail renders retained text as escaped, keyboard-focusable output with separate identity/binding details. Historical records without captured output do not gain fabricated logs.

`GET /assistant/boards/{board_id}/scenarios/{scenario_id}` requires exactly one of `expected_rev` (current-only) or explicit `rev` (owned historical inspection). Historical inputs retain their original digest and include the current board revision for stale-action guards. This read does not allow historical execution or automatically rebind assumptions. The UI disables board focus and new runs when it knows the saved board has advanced.

Reproduce the real editor workflow against the local Docker stack from `client`:

```powershell
$env:PCB_E2E_ORIGIN='http://127.0.0.1:3000'
node node_modules/@playwright/test/cli.js test e2e/assistant-spice-editor.spec.ts --workers=1 --reporter=line
```

This creates owned QA accounts/boards and calls the real API and solver. It requires local Chrome and configured database/private artifact storage; it does not require an inference key. Historical ownership/stale-execution checks can also be reproduced from `server` with `.venv/Scripts/python.exe tools/verify_scenario_history.py`.

Queued cancellation while the solver worker is unavailable has a separate real browser verifier: from `server`, run `.venv/Scripts/python.exe tools/verify_browser_analysis_cancel.py`. It refuses active analysis workloads or an already-paused worker, pauses only the local solver service, runs the actual editor submit/cancel/reload workflow and restores the original running state in `finally`. This check is opt-in in ordinary browser suites because it temporarily affects the worker. Native running-child cancellation is verified separately by `verify_spice_engine.py`.


`get_scenario_inputs` inspects one immutable revision-bound scenario with sections `overview`, `components`, `traces`, `spice_models`, `spice_exclusions`, `spice_scope` and `spice_observations`. Model rows preserve exact SI fields/source notes, component references, logical polarity and canonical net identities. `sources_only=true` filters only the model section; an optional exact UID/reference narrows a component section, while traces use trace IDs and observations accept net/component identities. No assumptions become verified specifications.

Pages contain at most ten rows and a 24,000-byte escaped-JSON budget before adding the cursor, leaving room for the DCP envelope/cursor under the model's default 32,000-byte tool budget. Long description/boundary text is returned losslessly in ordered chunks with character ranges and total lengths. A page is `partial` until its query-bound cursor is exhausted. Cursors bind owner-authorized board/revision, scenario ID/digest, section, target, source filter and requested limit. Output materializes only selected SPICE model rows. The new tool has the existing read authentication, rate, body and stale-revision checks; the model cannot use it to create or alter scenarios.


Scenario reuse is an explicit user operation, available for both calculator-only and SPICE cases. The Reuse saved scenario dialog discovers owned cases across revisions, displays the original immutable assumptions and a comparison with the current saved board, then requires acknowledgement. Comparison covers modeled pin/net identities, device identity/value/placement, operating trace geometry, layer/material/constraint changes and fingerprints/counts for wider physical changes that may invalidate thermal or boundary applicability. Hash summaries report changed geometry without substituting a geometric overlay or claiming every physical effect was modeled.

Review pages contain at most 20 changes and a 64,000-byte change-array budget. Scenario and acknowledgement histories use signed keyset cursors and metadata-only queries. The 15-minute signed review binds the user, board, original and target immutable revision IDs, original input digest, comparison digest and review policy version. Confirmation locks the board, repeats validation/comparison, verifies the exact binding and atomically saves the new case and its acknowledgement. Concurrent retries reuse the same target case/audit record. Identical assumptions retain their input digest; analysis cache identity still includes the new revision, so earlier results do not become current results.

Missing/removed/unfitted devices, unresolved logical pins or new whole-board devices without coverage block reuse. No component, net, model or numeric value is guessed or silently replaced. To change assumptions or replace identities, create a separately reviewed scenario using the operating/SPICE editor. Historical inputs and existing analysis jobs remain unchanged. Acknowledgement history remains inspectable after reload in the scenario and analysis views.

Additional authenticated routes:

- `GET /assistant/boards/{board_id}/scenarios`: paginated metadata across revisions; optional `rev` and signed `cursor`.
- `POST /assistant/boards/{board_id}/scenarios/{source_id}/rebind/preview`: `expected_rev`, optional change-page cursor; returns validation issues, revision changes and a signed review token when valid.
- `POST /assistant/boards/{board_id}/scenarios/{source_id}/rebind`: `expected_rev`, `review_token` and the actual boolean `acknowledge: true`.
- `GET /assistant/boards/{board_id}/scenarios/{scenario_id}/rebindings`: paginated saved source/target revision acknowledgements and review identities.

These operations use existing read/ownership/rate/stale-revision checks and 128 KiB request bodies. They are not inference tools; a model cannot acknowledge or rebind scenarios. Migration `20261021_0020` stores immutable reuse records. Reproduce database paging, rollback, retry/isolation and staleness checks from `server` with `.venv/Scripts/python.exe tools/verify_scenario_rebinding.py`.
