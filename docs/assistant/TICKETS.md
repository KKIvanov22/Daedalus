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
- [ ] A02: Authenticated revision-bound read tools and geometry pagination, stackup/constraints, ERC/DRC evidence. Verify isolation and stale revisions using real accounts.
- [ ] A03: Durable sessions/messages/tool traces/events; cancellation, quotas, retention and audit migrations.
- [ ] A04: Configured provider adapter, strict tool loop, model routing, budgets, grounding and reference validation; provider failure handling and privacy consent.
- [ ] A05: Editor chat, selection/viewport context, streamed events, evidence inspector, stable-ID highlights, safe actions and stale response handling.
- [ ] A06: Redis worker lifecycle, immutable analysis scenarios/artifacts, cancellation/retries/cache; SPICE and waveform summaries/windows; power/thermal/trace calculations with prerequisites and provenance.
- [ ] A07: Verified catalog/spec lookup, source provenance, safe document retrieval and component comparisons.
- [ ] A08: Typed immutable proposals, diff/check previews, approval binding, atomic commit, inverse transactions, post-commit checks and audit trail.
- [ ] A09: Proposal UI, before/after inspection, explicit approval, undo, conflict/cancellation workflows.
- [ ] A10: Objective optimization and multi-scenario alternatives backed by constraint evaluation.
- [ ] A11: Labeled evaluations, security/grounding/staleness tests, 10k-component scope benchmarks, telemetry and baseline comparisons.
- [ ] A12: Docker deployment, migrations, operational configuration/runbook; browser verification of complete real workflows; final review and completion audit.

## Verification log

- 2026-10-19: Existing Docker API, client, Redis and storage worker running; API healthy. Existing board services include revision locking, canonical commands, ERC/DRC, connectivity and DC simulation. User authorizes account creation and login for testing.
- A01 review: all six envelope models serialize to the supplied Draft 2020-12 schema; supplied context example validates. Ten focused tests include 10,000 components, ambiguous/foreign IDs, multi-pad logical pins and immutable snapshots. Full backend suite: 225 tests passed. This batch introduces domain projections only; real HTTP/browser checks follow with A02/A05. Browser automation inventory currently exposes no connected browser; investigate before UI verification.
