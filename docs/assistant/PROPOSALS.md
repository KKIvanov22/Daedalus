# Revision-bound proposals and approval

The full proposal/approval/undo workflow in section 7 of the assistant plan remains in progress. The canonical editor command engine, validation and revision history remain authoritative. A model response cannot approve or commit a change.

## Shared transaction preparation

`PcbService.prepare_operations` detaches a finite JSON command batch, checks the expected base revision and applies the existing canonical command validators. It freezes missing or null placement terminal-ID maps before preview, preserving explicit caller-provided maps. The same prepared batch therefore produces the same terminal identities in repeated previews and subsequent commit. Preparation does not save a revision. Catalog operations retain owned immutable version references; the planning copy resolves those references through the ordinary project catalog resolver. The proposal layer must bind both the prepared request and its resulting preview/check hashes and recheck them at commit.

`PcbService.stage_commit` locks and refreshes the current board, checks request idempotency and expected revision, resolves catalog versions, applies canonical commands, rejects reused operation IDs and invalid board structure, and stages the new revision, operations, validation and archival outbox. It flushes those rows but never commits or rolls back the caller's transaction. The caller must perform authorization first and own the complete transaction, including any approval-consumption and audit records. A failure must roll back all of those writes. This method is internal application infrastructure, not an authorization endpoint or model tool.

The ordinary editor `commit` method wraps staging in its existing public commit boundary, translates known operation-ID integrity failures and refreshes the saved result. Idempotent retries return the original revision and release the transaction's locks. Existing editor DRC/ERC findings remain reviewable saved evidence; this refactor does not change the editor's structural save policy. Assistant proposal acceptance policy will evaluate the actual before/after checks separately.

## Typed intent contracts

`proposal_operations.py` defines a closed discriminator for all 29 currently supported canonical command kinds. Each `type` selects a specific `payload`; arbitrary command fields, owner/project overrides, approval credentials and caller-selected operation IDs are rejected. Coordinates use exact canonical integer nanometres within the JSON safe-integer range. Booleans/floats cannot become coordinates, rotations are bounded integer degrees, and geometry, property and UUID-map sizes are bounded. UUID normalization collisions and repeated mapping targets are refused.

Omitted values remain omitted. Explicit null is accepted only for references whose canonical meaning is removal, such as a pad's net assignment; omit-only values cannot silently erase properties. Property changes require at least one supplied change. A supplied properties object replaces the complete property map; omission preserves it, and an empty map explicitly clears it. Likewise, omitted outline cutouts are preserved while an explicit empty list removes them. Package replacement maps existing terminal UUIDs to target pad UUIDs without renumbering net assignments; the canonical engine verifies the complete mapping against both packages. The generated schemas also express those presence rules, copper-zone net requirements, graphic point counts and distinct layer lists. Physical containment, lock state, owned version resolution, connectivity and manufacturing validity still require the canonical service and saved board context. Schema validation is not an engineering pass.

`ProposalIntent` contains the rationale, claimed benefit, risks and typed operations, bounded to 128 KiB of normalized UTF-8 JSON. `CreateProposalRequest` adds request identity and expected revision. `prepare_intent` revalidates detached Python values before serialization so a mutated integer cannot hide a boolean through JSON conversion. A create request is revalidated in full and its expected revision must equal the caller-bound preparation base. It assigns operation IDs only for new admission and freezes placement IDs through the shared service; retries must use the already stored prepared batch. This helper grants no authority and exposes no endpoint.

Generate `edit_proposal_operation.schema.json`, `edit_proposal_intent.schema.json` and `edit_proposal_create.schema.json` from `server` with:

```powershell
.venv/Scripts/python.exe tools/export_proposal_schemas.py
```

Before model edit tools are exposed, provide bounded exact canonical target reads. Rounded DCP micrometre positions must never be treated as an exact nanometre preimage or silently used to reconstruct an untouched coordinate. The immutable preview and eventual approval must bind the actual canonical values.

## Durable owned previews

`POST /assistant/boards/{board_id}/proposals` admits a typed draft. Admission locks the owner, project and board in that order, rechecks ownership/mapping, and runs the canonical preparation and preview services against the requested revision. It saves no board revision. The stored UTF-8 artifact contains the original intent, server-assigned prepared command IDs, frozen terminal IDs, exact materialized preview, compact changes and actual baseline/proposed editor validation reports. Separate SHA-256 values bind the scoped request, canonical base, preview and complete artifact. Coordinates retain integer nanometres. The check evidence lists the actual editor rules and explicitly marks SPICE, thermal and post-commit checks as not run.

PostgreSQL verifies ownership/revision bindings, body byte count and SHA-256. A trigger forbids rewriting the proposal, its bindings, hashes, deadlines or counts. The only update is one-way removal of the retained body, recording an expiry, dismissal or logout reason. Owner, project, board and base-revision foreign keys cascade deletion. These drafts currently have no conversation linkage; model creation tools remain unexposed until cancellation/conversation retention can govern their drafts.

The authenticated API supports board-scoped receipt paging, receipt inspection, exact JSON artifact download, bounded change pages, exact before/after change inspection and hash-bound dismissal. Change inspection reads the immutable base revision and verifies both entity hashes; it never reconstructs nanometres from DCP micrometres. Diffs include dependent terminals/net membership/library objects and collection ordering. Metadata lists do not load draft bodies. The browser gateway admits only these explicit shapes, preserves the artifact ETag and uses no-store responses.

`ASSISTANT_PROPOSAL_*` settings in `server/.env.example` configure per-user/project active-body counts, byte storage, daily admissions, body/receipt retention and request rates. Defaults are 64/32 bodies, 128/64 MiB, 128/64 new admissions per UTC day, a 24-hour body and 30-day receipt. Each artifact is capped at 16 MiB; normalized intent and HTTP create bodies retain their 128 KiB cap. Receipt retention must cover body retention. Admission and deadlines use PostgreSQL time. Dismissal does not reset the daily count.

An exact request retry returns the original receipt, including after another editor commit or body erasure. Different input or board/project bindings under the same owner/request ID return 409. A new request against a stale base returns 409 without silent rebase. Receipt tombstones preserve the original namespace for their fixed retention period; they contain identifiers/hashes/counts, not retained rationale, commands or preview geometry. After that bounded namespace expires, callers must inspect current history rather than assume unlimited idempotency. Committed transaction/audit records independently preserve once-only mutation identity after receipt expiry.

The retention worker clears expired bodies and deletes expired receipts in bounded `SKIP LOCKED` batches. Actual logout erases the owner's retained preview bodies under the same owner lock as admission. Logout also revokes pending approval credentials atomically. Approval, commit and protected undo-preview endpoints are described below; model mutation tools remain unexposed.

## Canonical rules and exact inverse journals

`set_rule` edits one of the seven existing `DesignConstraints` fields using an exact integer nanometre value. The canonical name/bound registry drives command validation and the typed proposal schema. Trace width, via diameter and drill minima are positive; clearance, edge and ring minima may explicitly be zero. All values stay within the JSON safe-integer range. Unknown rules, extra fields, booleans, strings and fractional numbers are rejected. Structural validation also reports invalid persisted constraint values. Applying a rule reruns the actual editor checks; increasing a width minimum can therefore produce a real `trace_too_thin` finding against existing copper. A changed rule alone establishes no manufacturing compliance. Canonical operation versions also require integer `1`; booleans/floats cannot masquerade as that version.

`domain/inverse_transactions.py` defines the closed `board_inverse/1` journal. `make_inverse` captures exact changed entity preimages, changed board fields and collection order from one committed canonical revision. This includes dependent terminals/net memberships, imported fitted/unversioned state, properties, geometry, library metadata and package replacement identities. Unchanged entities stay outside the journal. Shared exact JSON hashing/diff logic now lives in `domain/board_changes.py`; existing preview fingerprints retain their encoding.

The journal binds canonical board identity, source/expected revision numbers, complete expected/restored content hashes and each affected entity/field/order precondition. Revision is checked separately from the content fingerprint and always advances. Duplicate targets/order identities, unknown record fields and oversized journals are rejected; runtime limits are 100,000 changes and 16 MiB. Generation proves the inverse by applying it and comparing the complete original content hash. A structurally invalid original preimage is rejected before an approval can be consumed.

`apply_inverse` revalidates detached journal data and checks every precondition against the unchanged current board before applying the preimages. Canonical hydration must round-trip exactly, the restored fingerprint must match, and structural validation must succeed. A stale revision or any unrelated board change rejects the journal. Imported route geometry and terminal coordinates retain their original integer values. The result is a new board revision containing the exact original content; history is preserved.

`PcbService.stage_inverse_commit` is an internal caller-owned transaction primitive. Forward and inverse staging share `_stage_revision`, which executes actual editor validation and stages the snapshot, operation log, validation and archive outbox together without committing. The inverse log has a distinct `apply_inverse` record. Ordinary editor/model command dispatch rejects new `apply_inverse` commands. A stored inverse request retry recovers its original saved revision even after later edits, while different input under that request ID and new stale requests are refused. The application approval store authenticates scope, binds the protected stored journal digest and serializes the authorization/audit lifecycle.

Generate `board_inverse.schema.json` with the existing proposal schema exporter. The approval transaction below now binds the protected inverse journal. Protected undo now uses the shared approval lifecycle below; editor approval/undo controls remain required.

## Approval, publication and committed checks

The authenticated API now exposes proposal `approve`, `commit` and `revoke-approval` mutations, plus owned transaction metadata, audit and completed post-check downloads. These routes are explicitly admitted by the browser gateway. No model approval/commit tools exist. The editor proposal approval and undo controls remain unimplemented.

Approval requires the exact base revision, artifact hash, checks hash and explicit risk acknowledgement. The server reruns canonical preview/checks and proves the inverse before issuing a random credential once. Only its SHA-256 digest is retained; renewal closes the prior grant. Defaults are five minutes and 128/64 daily user/project grants, independently configurable through `ASSISTANT_APPROVAL_*`. Tokens never appear in audit payloads or validation-error input. Expiry uses database time and cannot exceed the proposal body deadline. Dismissal, revocation, expiry and logout clear the digest. Cleanup locks users, projects, boards and approvals in that order, including historical scope changes.

Commit rechecks ownership, exact hashes, current base, live credential and inverse, then stages the canonical revision, validation, archive outbox, consumed authorization, immutable transaction/inverse/audit, commit event and pending post-check in one database transaction. Deferred constraints reject incomplete consumption/publication, missing issuance audit and expiry before database commit. Audit events are append-only and credential-free; each transaction has one commit event. Standalone deletion of committed transactions is rejected; owning-scope cascades remain supported. Original request identity recovers its immutable result without reusing a token, even after subsequent board edits. Changed input under that identity is refused. No silent rebase occurs.

Proposal bodies retain their bounded lifecycle. Closed approval receipts and events expire with their configured receipt period; a newly closed old grant retains its event for at least one day. Committed transaction audit and inverse data are board history and survive preview erasure/logout until the owning scope is deleted. This does not yet implement conversation/turn linkage for model drafts.

The separate `assistant-postcheck-worker` evaluates the actual saved revision in a bounded child with no database, authentication or inference credentials. Durable jobs use expiring leases, attempt limits, retries and completion fencing; wrong, late or replayed results cannot publish. The child has wall-time, output, Linux CPU/address-space and container resource limits. Metadata exposes pending/running/completed/failed states and bounded error codes; only completed, hash-verified artifacts download. Results identify the exact revision/content and validation engine source, Python, Shapely and GEOS versions. A runtime/source mismatch fails explicitly as `engine_changed`; it never substitutes preview results. SPICE and thermal remain explicitly not run. Scope deletion removes the job; a running child remains bounded by its timeout and cannot resurrect a deleted result. Broader adversarial worker-loss/timeout/deletion coverage remains in A11.

The schema exporter includes approval input/grant, commit input, transaction metadata and post-check contracts. Settings and operational defaults are in `server/.env.example`.

## Protected undo proposals

`POST /assistant/transactions/{transaction_id}/undo-proposals` accepts the closed `edit_undo_proposal/1` request: an original request UUID, exact committed revision UUID, protected source inverse SHA-256 and bounded rationale/benefit/risks. It requires current ownership of the source transaction and its board/project. New admission requires that exact transaction revision to be the current head. Any intervening revision, even if content later matches, requires a fresh eligible transaction; there is no silent rebase or relaxed entity-only conflict policy.

The server reads and verifies the immutable stored inverse, applies all canonical preconditions, runs real baseline/proposed checks and retains an exact non-destructive preview through the same proposal quotas, body limits, receipt namespace, paging/change inspection and retention. The private prepared batch contains one frozen journal application; callers cannot submit inverse commands or arbitrary journals through this route or ordinary command dispatch. Its receipt/artifact identify `transaction_kind: undo`, `source_transaction_id` and the protected source hash. Existing edit artifacts remain readable as forward edits.

The normal explicit risk/hash-bound approval and commit endpoints authorize that precise undo preview. Publication calls shared inverse staging inside the same atomic approval/validation/archive/audit/post-check unit. Every undo gets a new revision and its own exact inverse. Undoing the latest undo can therefore restore the prior edited content, with another fresh preview and approval; it never resets revision numbers or rewrites history. Immutable transaction metadata and audit record source lineage. PostgreSQL validates proposal/source/current-head binding and transaction/approved-proposal lineage; scope deletion cascades the chain. Downgrade refuses to erase retained undo lineage. Original request recovery continues after later edits without reusing a consumed credential.

The editor undo UI and model proposal tools remain separate unfinished work. This API does not grant models approval or commit capability.

## Remaining implementation

- Expose typed model proposal tools with bounded exact canonical target reads and server-bound actor/project/board/revision identity.
- Bind requested analysis/scenario evidence to previews and results; preserve explicit missing prerequisites.
- Add conversation/turn linkage and cancellation/deletion handling for model-generated drafts.
- Build editor preview/diff and affected-object inspection, explicit approval/commit, cancellation and stale/conflict recovery. Dirty drafts and cross-tab account changes must not transfer authority.
- Build explicit editor undo controls around the protected undo-preview/approval API; each undo already creates a new revision and respects exact current-state conflicts.
- Complete adversarial lifecycle/resource gates, full editor workflows, actual provider proposal traces and the A10–A12 completion audit.

The API approval/publication lifecycle is implemented; the complete model-to-editor approval/undo experience remains open.

## Verification

Run from `server`:

```powershell
.venv/Scripts/python.exe tools/verify_board_transactions.py --browser
```

This creates isolated QA accounts/projects/boards and performs no inference. It validates a closed typed intent and freezes a real placement, checks repeated preview identity, then stages a revision and companion project metadata. A separate PostgreSQL connection must still see the old head and no new revision, validation or archival job. Explicit rollback must erase all staged work. A fresh staged commit must persist the preview's exact terminal IDs and companion metadata together; a genuine public API retry must reuse the saved revision, validation and outbox without another publication.

The optional browser phase runs four existing production editor workflows: settings/net save and reload, project-catalog placement, component actions and saved rebased undo. It requires all four to pass without skips and uses the shared credential-redacting browser runner. The companion metadata is a transaction verification control; it is not a substitute approval or audit implementation.

Run `.venv/Scripts/python.exe tools/verify_proposal_previews.py --browser` from `server` for the draft lifecycle. It checks actual PostgreSQL immutable-write rejection, exact idempotency, concurrent duplicate admission, foreign-owner denial, erasure rollback, daily limits after dismissal, expiry/logout erasure, bounded receipt expiry and stale-new-request rejection while recovering the original receipt. It also inspects exact change preimages. The real browser phase opens isolated editor boards and checks the production gateway, artifact hash/ETag, exact change pages, cross-origin/foreign-account denial, dismissal, login/logout cleanup and unchanged board revision. This gate performs no inference and does not stand in for approval, commit, undo or proposal UI verification.

Run `.venv/Scripts/python.exe tools/verify_inverse_transactions.py --browser` for actual inverse staging. It creates a fresh board through the public API, commits a placement/net assignment/track, then commits a component deletion and rule change. An independently connected observer cannot see the staged inverse, its validation/outbox or companion metadata. Rollback erases them all. Two concurrent publications using the same inverse request must produce one saved revision/validation/outbox, with every restored canonical value matching the original apart from the new revision number. A retry after a later editor commit recovers that original inverse revision. Changed/stale requests and a new public `apply_inverse` command are rejected. The companion metadata is a transaction test control, not an approval or audit substitute.

The browser phase requires both real preview workflows without skips: retained draft lifecycle and canonical rule editing. The rule workflow inspects actual baseline/proposed DRC evidence, exact before/after values and hashes, then performs an independent ordinary editor commit and reloads the saved board. It also checks stale draft admission and unchanged historical preview content. Neither workflow claims to exercise the still-unimplemented assistant approval or undo UI. No inference is used.

Run the approval native gate in the deployed API runtime, then the host browser gate:

```powershell
docker compose exec -T api .venv/bin/python tools/verify_approval_transactions.py
cd server
.venv/Scripts/python.exe tools/verify_approval_transactions.py --browser-only
```

The native gate verifies real credential rotation/isolation, uncommitted visibility, complete rollback, deferred incomplete-publication/issuance rejection, protected history, concurrent single publication, exact audit/inverse bindings, request recovery and actual child execution with lease fencing. Both browser workflows use the real editor, authenticated production gateway, saved revisions and durable post-check worker. These are gateway workflows; they do not claim a proposal approval UI. Running the native gate on a different host runtime deliberately produces a provenance mismatch for that host's primary proposal; run it in the API image for matching deployed checks. No inference is used.

Verify protected undo using `docker compose exec -T api .venv/bin/python tools/verify_undo_transactions.py`, then run `.venv/Scripts/python.exe tools/verify_undo_transactions.py --browser-only` from `server`. The native gate uses real PostgreSQL transactions, independent observers and actual saved-revision checks; it covers exact placement/rule preimages, rollback, incomplete publication, concurrent recovery, immutable lineage, stale source refusal, undo of undo and rollback-only owning-board deletion. The browser gate exercises the real authenticated production gateway and editor reload, explicit grants, current-state conflicts and actual worker results. These are gateway checks, not an implemented undo panel.
