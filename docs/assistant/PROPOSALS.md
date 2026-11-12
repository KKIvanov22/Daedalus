# Revision-bound proposals and approval

The full proposal/approval/undo workflow in section 7 of the assistant plan remains in progress. The canonical editor command engine, validation and revision history remain authoritative. A model response cannot approve or commit a change.

## Shared transaction preparation

`PcbService.prepare_operations` detaches a finite JSON command batch, checks the expected base revision and applies the existing canonical command validators. It freezes missing or null placement terminal-ID maps before preview, preserving explicit caller-provided maps. The same prepared batch therefore produces the same terminal identities in repeated previews and subsequent commit. Preparation does not save a revision. Catalog operations retain owned immutable version references; the planning copy resolves those references through the ordinary project catalog resolver. The proposal layer must bind both the prepared request and its resulting preview/check hashes and recheck them at commit.

`PcbService.stage_commit` locks and refreshes the current board, checks request idempotency and expected revision, resolves catalog versions, applies canonical commands, rejects reused operation IDs and invalid board structure, and stages the new revision, operations, validation and archival outbox. It flushes those rows but never commits or rolls back the caller's transaction. The caller must perform authorization first and own the complete transaction, including any approval-consumption and audit records. A failure must roll back all of those writes. This method is internal application infrastructure, not an authorization endpoint or model tool.

The ordinary editor `commit` method wraps staging in its existing public commit boundary, translates known operation-ID integrity failures and refreshes the saved result. Idempotent retries return the original revision and release the transaction's locks. Existing editor DRC/ERC findings remain reviewable saved evidence; this refactor does not change the editor's structural save policy. Assistant proposal acceptance policy will evaluate the actual before/after checks separately.

## Typed intent contracts

`proposal_operations.py` defines a closed discriminator for all 28 currently supported canonical command kinds. Each `type` selects a specific `payload`; arbitrary command fields, owner/project overrides, approval credentials and caller-selected operation IDs are rejected. Coordinates use exact canonical integer nanometres within the JSON safe-integer range. Booleans/floats cannot become coordinates, rotations are bounded integer degrees, and geometry, property and UUID-map sizes are bounded. UUID normalization collisions and repeated mapping targets are refused.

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

An exact request retry returns the original receipt, including after another editor commit or body erasure. Different input or board/project bindings under the same owner/request ID return 409. A new request against a stale base returns 409 without silent rebase. Receipt tombstones preserve the original namespace for their fixed retention period; they contain identifiers/hashes/counts, not retained rationale, commands or preview geometry. After that bounded namespace expires, callers must inspect current history rather than assume unlimited idempotency. Future committed proposal/audit records must independently preserve once-only mutation identity.

The retention worker clears expired bodies and deletes expired receipts in bounded `SKIP LOCKED` batches. Actual logout erases the owner's retained preview bodies under the same owner lock as admission. Approval credentials do not exist yet. No approval, commit or undo endpoint/model tool is introduced by this preview API.

## Remaining implementation

- Finish planned operation support beyond the current editor registry, including canonical rule editing and its inverse. Wire the typed registry into durable admission and model tools, with bounded exact canonical target reads. Model actor/project/board/revision identity must come from the worker context.
- Extend durable previews with bound analysis/scenario evidence where requested. Missing solver/model/scenario inputs must stay explicit.
- Conversation/turn linkage and cancellation/deletion handling for model-generated drafts; retention and logout handling for the forthcoming approval credentials. Owned preview inspection/paging, bounded admission/storage, expiry, dismissal, parent cascades and logout body erasure are implemented.
- Explicit approval of one immutable proposal using a server-issued expiring authorization bound to owner, project, board, base revision, proposal and preview/request hashes. Store a protected token digest, serialize consumption, and never expose approval or commit through model tools.
- One atomic commit containing the validated board revision, consumed authorization, proposal transaction, inverse commands and audit evidence. Reject stale or mismatched requests without silent rebase; recover uncertain delivery using the original request identity.
- Actual checks against the committed revision, with provenance and explicit pending/failed/not-run states. Never label preview checks or missing simulation as a completed post-commit pass.
- Exact validated inverse transactions covering the supported commands and dependent entities, including terminal identities, assignments, library changes and package replacement. Undo creates a new revision and rejects conflicts rather than replacing history.
- Editor preview/diff and affected-object inspection, explicit approval/commit, cancellation, stale/conflict recovery and undo. Dirty local drafts and cross-tab account changes must not carry approvals to a different base or account.
- Real PostgreSQL race/rollback/authorization tests, complete Docker/browser workflows and a successful actual provider proposal trace, followed by the full completion audit.

These are implementation requirements, not claims of current proposal support. In particular, the shared staging primitive alone does not provide an approval token, proposal persistence, proposal UI, inverse transaction or model mutation capability.

## Verification

Run from `server`:

```powershell
.venv/Scripts/python.exe tools/verify_board_transactions.py --browser
```

This creates isolated QA accounts/projects/boards and performs no inference. It validates a closed typed intent and freezes a real placement, checks repeated preview identity, then stages a revision and companion project metadata. A separate PostgreSQL connection must still see the old head and no new revision, validation or archival job. Explicit rollback must erase all staged work. A fresh staged commit must persist the preview's exact terminal IDs and companion metadata together; a genuine public API retry must reuse the saved revision, validation and outbox without another publication.

The optional browser phase runs four existing production editor workflows: settings/net save and reload, project-catalog placement, component actions and saved rebased undo. It requires all four to pass without skips and uses the shared credential-redacting browser runner. The companion metadata is a transaction verification control; it is not a substitute approval or audit implementation.

Run `.venv/Scripts/python.exe tools/verify_proposal_previews.py --browser` from `server` for the draft lifecycle. It checks actual PostgreSQL immutable-write rejection, exact idempotency, concurrent duplicate admission, foreign-owner denial, erasure rollback, daily limits after dismissal, expiry/logout erasure, bounded receipt expiry and stale-new-request rejection while recovering the original receipt. It also inspects exact change preimages. The real browser phase opens isolated editor boards and checks the production gateway, artifact hash/ETag, exact change pages, cross-origin/foreign-account denial, dismissal, login/logout cleanup and unchanged board revision. This gate performs no inference and does not stand in for approval, commit, undo or proposal UI verification.
