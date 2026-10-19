# Assistant implementation tickets

Goal: implement the complete DAEDALUS_ASSISTANT_PLAN.md against the existing editor, with reviewed, tested commit batches. No item is complete until its acceptance criteria have evidence.

## Decisions

- The existing canonical Daedalus board and PostgreSQL revision records remain authoritative. DCP is a projection.
- Canonical geometry uses integer nanometers; DCP uses integer micrometers. Preserve canonical precision for editing and explicitly report projection rounding.
- Electrical adjacency comes from canonical terminal net assignments, independently of routed copper connectivity.
- Reuse PcbService preview/commit, existing validation and solvers. The model cannot write directly.
- Model identifiers and provider credentials must be configured; never fabricate a model-backed answer when configuration is absent.

## Batches

- [x] A01: Strict DCP models and companion schema compatibility; bounded indexed graph; revision-scoped context builder. Test zero/unknown values, pin/pad identity, high fanout, truncation, units and immutable snapshots.
- [x] A02: Authenticated revision-bound read tools and geometry pagination, stackup/constraints, ERC/DRC evidence. Verify isolation and stale revisions using real accounts.
- [ ] A03: Durable sessions/messages/tool traces/events; cancellation, quotas, retention and audit migrations.
- A03 progress: session/message/event/tool-run migration, idempotency, active-turn database constraint, ownership, provider consent, per-user request rates, history pagination, cancellation, resumable SSE, durable worker execution/leases, daily user/project token reservations and evidence retrieval implemented. Remaining: retention controls and audit cleanup with A06/A12.
- [x] A04: Configured provider adapter, strict tool loop, configurable model tiers, budgets, grounding and reference validation; provider failure handling and privacy consent.
- [x] A05: Editor chat, selection/viewport context, streamed events, evidence inspector, stable-ID highlights, safe actions and stale response handling.
- A05 review: implemented the editor assistant tab, bounded authenticated Next.js gateway, real streaming conversation/history, Markdown with remote images disabled, evidence inspector, typed focus/highlight/analysis actions, provider-bound consent/revocation, saved-state preparation, and streamed board-revision invalidation. Real Gemini browser workflow passed with accessibility checks. Explicit Ask again submits a fresh turn after a provider failure. Opening the panel clears transient placement previews while preserving selection.
- [ ] A06: Redis worker lifecycle, immutable analysis scenarios/artifacts, cancellation/retries/cache; SPICE and waveform summaries/windows; power/thermal/trace calculations with prerequisites and provenance.
- [ ] A07: Verified catalog/spec lookup, source provenance, safe document retrieval and component comparisons.
- [ ] A08: Typed immutable proposals, diff/check previews, approval binding, atomic commit, inverse transactions, post-commit checks and audit trail.
- [ ] A09: Proposal UI, before/after inspection, explicit approval, undo, conflict/cancellation workflows.
- [ ] A10: Objective optimization and multi-scenario alternatives backed by constraint evaluation.
- [ ] A11: Labeled evaluations, security/grounding/staleness tests, 10k-component scope benchmarks, telemetry and baseline comparisons.
- [ ] A12: Docker deployment, migrations, operational configuration/runbook; browser verification of complete real workflows; final review and completion audit.

## Verification log

- A05 final review (2026-10-19): 264 backend tests and 121 frontend unit tests passed; TypeScript and targeted ESLint checks passed. Production Docker builds and migration drift check passed. Final real Gemini browser workflow passed in 58.1 seconds, covering selected-board scope, recorded evidence, focus/highlights, history after reload, external revision invalidation, refresh and consent revocation, with no assistant accessibility violations. Three existing browser regressions passed (KiCad import, narrow editor and routing/save). Screenshots inspected. Corrected illustrative DCP coordinates to micrometers and enforced action target requirements in the companion schema. Usage accounting now includes Gemini thought tokens and records cached-input/reasoning subsets. A real provider HTTP 503 was also observed and surfaced as unavailable; no synthetic answer substituted.
- 2026-10-19: Existing Docker API, client, Redis and storage worker running; API healthy. Existing board services include revision locking, canonical commands, ERC/DRC, connectivity and DC simulation. User authorizes account creation and login for testing.
- A01 review: all six envelope models serialize to the supplied Draft 2020-12 schema; supplied context example validates. Ten focused tests include 10,000 components, ambiguous/foreign IDs, multi-pad logical pins and immutable snapshots. Full backend suite: 225 tests passed. This batch introduces domain projections only; real HTTP/browser checks follow with A02/A05. Browser automation inventory currently exposes no connected browser; investigate before UI verification.
- A02 review: 236 backend tests passed. Real Docker workflow (`server/tools/verify_assistant_workflow.py`) created two accounts and an actual three-component board, saved assignments and a component move, verified authentication/ownership, all read tools, geometry, pagination, tampered cursors, stale revision rejection and refreshed coordinates. First successful board: `13e40e04-873f-485c-a04d-2749002c3863`, revision 4. API rebuilt with the final body-size/cursor checks. Opera connector reauthenticated; real app login page rendered at `http://localhost:3000/`. Connector exposes navigation/inspection; Windows computer-use runtime still fails before initialization, so interactive browser workflows remain pending.
- A03 persistence review: deployed migration `20261019_0013`; `alembic check` reports no new operations. Real Docker test created board `52ac27c7-0276-4b06-92c8-d8fe32244c5f`, verified consent rejection, cross-account session isolation, duplicate-request reuse, request-ID conflict, concurrent-turn rejection, cancellation persistence, history, and ordered SSE replay. Six focused lifecycle/SQL invariant tests pass. Model execution and retention are still open; queued messages are durable, and worker implementation follows.
- Provider steering: user requests Gemini for testing cost and modular providers so switching credentials/configuration does not require editor/tool changes. Implement Gemini, OpenAI and configurable OpenAI-compatible adapters; no provider-specific assumptions in DCP.
- A04 review: 260 backend tests passed. Real Gemini capability check and two full worker-backed board turns passed. Final post-migration run: board `a6bb9299-24ad-43d1-a3ce-ed4044d8c05e`, session `725c9e92-4cd8-4806-9038-af87716737ef`, message `e7b023fc-cddb-4d36-a435-6fe83e1c18e8`; overview and constraint reads grounded the answer, 4,292 actual tokens. PostgreSQL verification confirms both user/project quota rows charged exactly 4,292 tokens, with zero outstanding reservations. `alembic check` reports no schema drift. Full live lifecycle/read workflow also passed on board `24e08dc8-93ee-4139-8f60-da3e14a0962c` with worker running.
- Live provider diagnosis: raw Docker env preserved surrounding whitespace in the pasted key; trim surrounding whitespace and reject embedded whitespace before constructing headers. Gemini 3.8 Flash returned 503 despite being listed. Gemini 2.5 Flash passed actual tool calls and is configured locally. Keys were never printed or staged. Provider setup and extension instructions: `PROVIDERS.md`.

## Read gateway

`POST /assistant/boards/{board_id}/context` accepts `expected_rev`, `text`, selected IDs, optional viewport, L0/L1, hops and node limit. Returns DCP context plus deterministic inventory. It does not create a conversation.

`POST /assistant/boards/{board_id}/tools` accepts `expected_rev`, a whitelisted `tool`, and typed scope parameters. Supports overview, component, net, bounded subgraph, geometry slice, stackup, constraints, ERC and DRC. Reads require bearer authentication and board ownership. Stale revisions return 409; missing/foreign boards return 404. Per-user reads are configured with `ASSISTANT_READ_RATE_LIMIT`. Request bodies are capped at 128 KiB before JSON parsing. Net/check/geometry cursors expire after one hour and are signed against exact board/revision/query scope.
