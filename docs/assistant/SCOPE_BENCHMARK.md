# Scope benchmark study

This frozen manifest measures the plan's 10,000-component scope case. It does not measure engineering-answer quality, image understanding, HTTP/database/browser latency or the entire A11 acceptance matrix.

The experimental unit is one generated board world (seed and topology). The fixture has two explicitly mapped passive pins per component, canonical integer nanometres, deterministic UUIDs, two copper layers and user-specified stackup. Four-component local islands and a shared-return topology exercise both complete local neighborhoods and a 10,000-member net. These are synthetic circuit fixtures with deliberately unrouted copper; no manufacturing or electrical-function pass is claimed.

Within each world, L0, bounded one-hop L1, paged net membership and whole-board canonical JSON describe the same saved snapshot and selected component. No model or alternate board is selected after observing timings. The changed factor is the representation/read scope. Three development seeds and three disjoint audit seeds are fixed before the first measurement; both topologies use each seed. Audit results estimate this frozen implementation. A change informed by audit findings requires a new manifest/version and new audit seeds before another promotion claim.

The manifest fixes three cold projection builds and thirty warm context samples per world. Fixture generation is excluded; cold projection includes the real immutable deep copy and index construction. Warm contexts and membership pages include JSON serialization. Whole-board serialization is measured separately. Timings are `perf_counter_ns` wall times in the declared runtime. Results cluster by seed: each partition has three seed clusters and six topology records, with repeated timings correlated within a world and paired topologies correlated within a seed. These patterned synthetic fixtures are not independent real circuit designs; UUID/selection variation does not establish independent design ancestry. Per-world mean and nearest-rank p95, raw samples, paired byte sizes and exact correctness outcomes are retained. Machine-to-machine timings are not ranked as a matched improvement experiment.

Promotion requires every frozen latency/payload gate and exact target/scope/pagination assertion to pass on every audit world. The thresholds are local implementation regression budgets, not a universal service SLA. A smaller payload alone does not prove better answers or lower paid task cost. Failed and unavailable measurements remain in the report; thresholds, seeds and budgets are not relaxed to rescue a failed run.

Optional configured-provider token counting runs the model's tokenizer over each exact content payload. Counts exclude instructions, tool declarations, conversation history and generated output. They are never estimated from bytes or from another provider's tokenizer. Unsupported/unavailable counters produce explicit missing metrics. Inference latency, task correctness, dollars per task, image-only comparison and paid whole-turn baselines remain separate required evaluations. Token counting must not generate an answer, change the configured provider/model or expose a key in the manifest/report.

Each run retains the manifest/hash, canonical input hashes, selected identities, runtime/dependency metadata, raw timing records, correctness assertions and a frozen source snapshot. Development and audit outputs are separate. Existing output/snapshot paths are refused, including concurrent duplicate writers; choose a fresh output filename for every replication. This makes a failed result reviewable without changing its evidence after the fact. The closed companion manifest schema is generated with `server/tools/export_evaluation_schemas.py`; disjoint seeds and distinct topologies also have semantic validation.

Run from the repository root:

```powershell
server/.venv/Scripts/python.exe server/tools/benchmark_assistant_scope.py --partition development --output client/test-results/scope-development.json
server/.venv/Scripts/python.exe server/tools/benchmark_assistant_scope.py --partition audit --count-tokens --output client/test-results/scope-audit.json
```

Do not build images, run other CPU benchmarks or redeploy during the timed study. Each output has a companion source ZIP; retain both. The optional counter resolves the existing configured provider and model. Gemini uses the documented [`models.countTokens` endpoint](https://aistudio.google.com/api-reference/tokens), pinned to API revision `2026-05-20`; it sends exact text content and never invokes generation. See the publisher's [token counting guide](https://aistudio.google.com/docs/tokens). Other adapters may implement the optional `count_text_tokens` capability; an unsupported counter remains explicit. L2 counts use the exact serialized membership pages joined by newlines, without an invented complete-board inference prompt. Failed first-counter availability stops further counter calls while preserving every native measurement and missing token metric.

The same audit can run in the deployed API image, using its installed package sources and inherited configuration:

```powershell
docker compose cp docs/assistant/scope_benchmark.manifest.json api:/tmp/scope_benchmark.manifest.json
docker compose exec -T api .venv/bin/python tools/benchmark_assistant_scope.py --partition audit --manifest /tmp/scope_benchmark.manifest.json --count-tokens --output /tmp/scope-docker-audit.json
docker compose cp api:/tmp/scope-docker-audit.json client/test-results/scope-docker-audit.json
docker compose cp api:/tmp/scope-docker-audit.sources.zip client/test-results/scope-docker-audit.sources.zip
```

Treat this as a runtime replication of the frozen study, not a new independent design sample or a ranking between operating systems. Stop other local benchmark/test/build work for its timed portion. This command creates no database records and does not change saved boards.

## Verified run — 2026-11-27 UTC

The development worlds and both Windows/Linux audit executions passed the frozen native gates. The retained [Docker audit report](evaluations/scope-audit-linux-20261127.json) records six topology worlds in three seed clusters, 10,000 components and 20,000 explicit pad terminals per world, three cold builds, thirty warm samples and exact source/input hashes. Linux used Python 3.11.18, Pydantic 2.13.5, Shapely 2.2.0 and GEOS 3.14.1. All 95 frozen source files match the reviewed workspace bytes. No gate or sample budget was increased after measurement.

| Docker audit metric | Local islands | Shared return |
|---|---:|---:|
| L0 content tokens | 270–278 | 278–280 |
| Bounded L1 content tokens | 1,207–1,242 | 20,502–20,584 |
| Whole canonical JSON content tokens | 7,850,789–8,060,249 | 7,843,295–7,882,716 |
| Cold projection p95 | 1,132–1,221 ms | 1,069–1,179 ms |
| Warm L1 p95 | 0.25–0.28 ms | 3.68–3.90 ms |
| Whole-board serialization p95 | 571–574 ms | 549–567 ms |
| Exact membership pages | 1 | 100 |
| Membership-page p95 | 0.14–0.59 ms | 0.36–0.73 ms |

Gemini `gemini-3.8-flash` returned actual tokenizer counts for all twenty-four audit payloads. The report identifies the configured model and observation time; it does not establish immutable provider weights. These are content-only counts. Production turns initially send L0; L1 here measures the explicitly requested bounded projection. Full shared-return enumeration consumed 472,716–474,103 content tokens across its hundred pages, above the application's unchanged 40,000-token whole-turn budget before instructions/history/output. A paid model turn must retain explicit partial scope rather than presenting that enumeration as complete. No generation, engineering-answer comparison or paid task-cost measurement ran.

Cold projection construction cost more than serializing the whole board once in this fixture. Its warm-read timing and smaller payload are separate results; first-request service latency and engineering-answer quality remain unmeasured. Image-only and real-circuit task baselines, paid complete-turn usage, security/grounding evaluations, service/browser latency and A10 optimization acceptance remain open.

The exact retained report SHA-256 is `afd1d3d53a78d12e01d5b99a7ccdcd50994a7a64deb89c9ba8a1b3cba5e6b64d`; manifest SHA-256 is `1b22e849283f20a9eb96065f98edce5030a07d311da649825e3a8ffbc1e5720f`. The frozen source ZIP is retained locally as `client/test-results/scope-docker-audit.sources.zip`, SHA-256 `691492bab2117ebc5d8c04ff8ce01ddb16696c135bfe8f56fe300af24a4b897e`. Preserve it alongside the report if moving the evidence out of this workspace.

## Saved service and browser load — 2026-12-02

This separate workflow imported and read an owned, persisted 10,000-component, 20,000-terminal shared-return board through the public API, editor and assistant read routes. The API ran in Docker against the configured PostgreSQL service; the Compose client used the production Next.js server, driven by Playwright Chromium with its Chrome channel. It verifies the real editor import and reload behavior, not a model answer or routed/manufacturable board. Each project was deleted and each evaluation session was logged out; evaluation account rows are retained and contain no user-owned design data.

The initial runs below used the same image (`sha256:38bcf82fdaedaed9c3a0d4a55462972cee726ec468de50acc14d1878d88b1392`) and identical deterministic source (`bef7ad7cdf9372c97dcd0dfacd02a82ef743cc23dee5b4670f6328a46983df80`). Cache size was verified inside each container. These exploratory reports completed all 100 pages and checked returned counts and uniqueness. They did not compare the returned component IDs against the expected set derived from saved terminal-to-net assignments; do not use them as strict membership-correctness evidence.

| API projection cache | Complete import-to-100-page workflow | Membership page latency p50 / p95 | L1 context | Peak API container memory |
|---|---:|---:|---:|---:|
| Disabled (0 MiB), one exploratory run | 736,597 ms | 6,322 / 9,152 ms | 7,186 ms | 499,856,179 bytes |
| 128 MiB, two exploratory runs | 134,228–142,757 ms (median 138,492 ms; p95 142,757 ms, n=2) | 681–683 / 730–1,177 ms | 473–474 ms | 491,572,429–580,806,246 bytes |

The cached runs reduce the measured warm L1 and membership-page latency on this fixture. Full-board, conditional ETag and editor reads varied substantially between runs; see the raw reports for every status, response size, sample and timing. Container peak memory includes the API process baseline and unrelated runtime overhead, so it is not an isolated cache-memory delta. The 128 MiB cache uses a fixed eight-times-canonical-JSON size estimate; this is an estimated-entry cap, not an allocator-enforced process-RSS cap. These few sequential runs are service evidence, not a production SLA or broad load test. One disabled-cache end-to-end run and two cached end-to-end runs do not establish population percentiles.

| Production browser measure | Result |
|---|---:|
| UI import request through editor ready | 64,499 ms |
| Full editor reload latency, five samples | median 11,894 ms; p95/max 16,036 ms |
| Board API reads during initial open and reloads, six samples | median 8,890 ms; p95 13,484 ms |
| Persisted data verified from the owned board | 10,000 components, 20,000 terminals, one shared component definition and one footprint definition |
| Axe accessibility violations | 0 |

Raw exploratory evidence: [cached API run 1](evaluations/scope-api-load-cached-20261202.json), [cached API run 2](evaluations/scope-api-load-cached-repeat-20261202.json) and [uncached API run](evaluations/scope-api-load-uncached-20261202.json). The earlier [production browser workflow](evaluations/scope-browser-load-20261202.json) did import the saved board, reload the editor and pass Axe; the stricter rerun is recorded below. The closed [saved-board load report schema](saved_board_load_report.schema.json) is validated before new reports are written.

## Strict saved-board verification - 2026-12-10

The strict API reports compare the complete paged member-ID set with IDs derived from the imported, persisted canonical board's pad-to-net assignments. Every report passed all 100 pages, exact set equality, duplicate detection, ownership/revision checks, ETag 304, assistant context/tool reads and cleanup. The Dec 2 strict pair is retained as a historical image; it is not pooled with the current image's measurements.

| Docker API image | Projection cache | Complete import-to-100-page workflow | Membership p50 / p95 | L1 context | Peak API container memory |
|---|---:|---:|---:|---:|---:|
| `38bcf82` (Dec 2) | 0 MiB | 908,915 ms | 7,908 / 9,517 ms | 9,006 ms | 510,237,082 bytes |
| `38bcf82` (Dec 2) | 128 MiB | 142,897 ms | 688 / 766 ms | 595 ms | 700,868,198 bytes |
| `7cf48ba` (Dec 10) | 0 MiB | 600,771 ms | 5,299 / 7,608 ms | 4,232 ms | 503,421,338 bytes |
| `7cf48ba` (Dec 10) | 128 MiB | 95,904 ms | 496 / 515 ms | 353 ms | 490,838,426 bytes |

The Dec 10 cached and uncached runs use the same Docker image (`sha256:7cf48ba618f01b7b45862c40e10a37f5c7a3ad55e5f2fc636e69fb76ec0bbb5d`), deterministic source hash (`bef7ad7cdf9372c97dcd0dfacd02a82ef743cc23dee5b4670f6328a46983df80`), 10,000 components, 20,000 terminals and 100 membership pages. In this single matched pair, the cached workflow took 6.3 times less elapsed time; membership p50 and p95 were 10.7 and 14.8 times lower. These are one run per cache setting, not population percentiles. Peak container memory includes process baseline/runtime overhead and does not isolate cache allocation. The configured 128 MiB cap is based on an eight-times-canonical-JSON size estimate, not an allocator-enforced RSS limit.

Raw strict API reports: [Dec 2 uncached](evaluations/scope-api-load-uncached-verified-20261202.json), [Dec 2 cached](evaluations/scope-api-load-cached-verified-1-20261202.json), [Dec 10 uncached](evaluations/scope-api-load-uncached-verified-20261210.json) and [Dec 10 cached](evaluations/scope-api-load-cached-verified-2-20261210.json).

The production Compose editor also passed a fresh Dec 10 browser run. It imported the same deterministic 10k/20k board, opened the editor, expanded the initially collapsed Board summary to verify 10,000 components, reloaded five times, and passed Axe with zero violations. Import-to-ready was 43,024 ms; reload p50/p95 were 9,544/21,907 ms; six board API reads had 6,711 ms median and 18,488 ms p95. The persisted response was 12,578,940 bytes, with one component and one footprint definition. The project was deleted and the evaluation session logged out; its registered QA account remains.

| Production browser measure | Dec 2 | Dec 10 |
|---|---:|---:|
| Import request through editor ready | 64,499 ms | 43,024 ms |
| Five editor reloads, median / p95 | 11,894 / 16,036 ms | 9,544 / 21,907 ms |
| Board API reads, median / p95 | 8,890 / 13,484 ms | 6,711 / 18,488 ms |
| Axe violations | 0 | 0 |

Raw browser evidence: [Dec 2](evaluations/scope-browser-load-20261202.json) and [Dec 10](evaluations/scope-browser-load-20261210.json). Report validation covers all saved API and browser reports.

Reproduce the measurements from the `server` directory with a running local Compose stack. Use a separate API container with `ASSISTANT_PROJECTION_CACHE_MIB=0` for the uncached pass and the configured 128 MiB API service for cached passes; record a fresh output filename for each run. The browser command generates its own deterministic fixture and test account, then uses the real local UI:

```powershell
uv run --offline python tools/benchmark_saved_board_load.py --api http://127.0.0.1:8000 --memory-container pcb-api-1 --output docs/assistant/evaluations/<fresh-api-report>.json
uv run --offline python tools/verify_saved_board_browser_load.py --output docs/assistant/evaluations/<fresh-browser-report>.json
```

The current A11 saved-board service/browser load subtask is complete for this defined 10k synthetic case. Labeled real-circuit/provider answer evaluation, privacy-preserving operational telemetry and larger representative service-load samples remain open; see the A11 tickets.
