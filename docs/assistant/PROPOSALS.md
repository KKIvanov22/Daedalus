# Revision-bound proposals and approval

The full proposal/approval/undo workflow in section 7 of the assistant plan remains in progress. The canonical editor command engine, validation and revision history remain authoritative. A model response cannot approve or commit a change.

## Shared transaction preparation

`PcbService.prepare_operations` detaches a finite JSON command batch, checks the expected base revision and applies the existing canonical command validators. It freezes missing or null placement terminal-ID maps before preview, preserving explicit caller-provided maps. The same prepared batch therefore produces the same terminal identities in repeated previews and subsequent commit. Preparation does not save a revision. Catalog operations retain owned immutable version references; the planning copy resolves those references through the ordinary project catalog resolver. The proposal layer must bind both the prepared request and its resulting preview/check hashes and recheck them at commit.

`PcbService.stage_commit` locks and refreshes the current board, checks request idempotency and expected revision, resolves catalog versions, applies canonical commands, rejects reused operation IDs and invalid board structure, and stages the new revision, operations, validation and archival outbox. It flushes those rows but never commits or rolls back the caller's transaction. The caller must perform authorization first and own the complete transaction, including any approval-consumption and audit records. A failure must roll back all of those writes. This method is internal application infrastructure, not an authorization endpoint or model tool.

The ordinary editor `commit` method wraps staging in its existing public commit boundary, translates known operation-ID integrity failures and refreshes the saved result. Idempotent retries return the original revision and release the transaction's locks. Existing editor DRC/ERC findings remain reviewable saved evidence; this refactor does not change the editor's structural save policy. Assistant proposal acceptance policy will evaluate the actual before/after checks separately.

## Remaining implementation

- Strict typed proposal operations covering the planned canonical edits, including rules, with exact units, IDs, bounds, lock-state checks and generated public schemas. Model actor/project/board/revision identity must come from the worker context.
- Durable immutable proposal inputs, materialized preview/diff/check evidence and hashes, explicit affected entities, rationale, claimed benefit, risks and checks not run. Missing solver/model/scenario inputs must stay explicit.
- Owner-scoped inspection and paging; bounded storage/admission and expiry; cancellation, conversation/project deletion and logout handling for retained drafts and approval credentials.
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

This creates isolated QA accounts/projects/boards and performs no inference. It freezes a real placement, checks repeated preview identity, then stages a revision and companion project metadata. A separate PostgreSQL connection must still see the old head and no new revision, validation or archival job. Explicit rollback must erase all staged work. A fresh staged commit must persist the preview's exact terminal IDs and companion metadata together; a genuine public API retry must reuse the saved revision, validation and outbox without another publication.

The optional browser phase runs four existing production editor workflows: settings/net save and reload, project-catalog placement, component actions and saved rebased undo. It requires all four to pass without skips and uses the shared credential-redacting browser runner. The companion metadata is a transaction verification control; it is not a substitute approval or audit implementation.
