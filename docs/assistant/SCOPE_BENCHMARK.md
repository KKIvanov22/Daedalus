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
