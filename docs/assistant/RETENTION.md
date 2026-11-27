# Conversation retention and erasure

Conversation privacy is independent of model-provider availability. Owners can select a retention period before the first prompt, inspect or change it later, and request permanent deletion from Conversation privacy. Policy and deletion APIs require both session ownership and current project ownership. These controls are not inference tools.

New conversations default to `ASSISTANT_RETENTION_DEFAULT_DAYS` (30), with an owner-selectable period of 1 through `ASSISTANT_RETENTION_MAX_DAYS` (365). Both settings can be configured up to 3,650 days; the default must not exceed the maximum. Expiry is an absolute UTC timestamp. Actual conversation events, including submitted turns, worker progress and explicit policy changes, extend a live conversation's deadline. Reading history, inspecting evidence and receiving heartbeats do not. Changing the policy starts a new deadline at that activity; an expired/deleted conversation cannot be revived through these APIs.

Migration `20261022_0021` preserves existing conversations with a null policy and null expiry. Installing this feature does not silently expire historical user data. Their privacy view states that automatic expiry is unset until the owner chooses a period. Public creation cannot use null to bypass retention: omitting the period or supplying null selects the service default. Subsequent policy changes require a bounded integer, not a boolean, string, fraction or indefinite value.

## API

| Method and path | Behavior |
| --- | --- |
| `POST /assistant/sessions` | Optional `retention_days` selects a bounded period; the default is exposed by capabilities. |
| `GET /assistant/sessions/{id}/retention` | Metadata-only policy/deadline read; no model call or history payload. |
| `POST /assistant/sessions/{id}/retention` | `{ "days": 7 }` changes the owner's policy and records a conversation event. |
| `POST /assistant/sessions/{id}/delete` | `{ "acknowledge": true }` durably requests erasure and returns HTTP 202. |

Deletion immediately hides the conversation from lists, history, evidence, event access and future worker claims. Retrying an accepted deletion while its tombstone remains returns the same receipt. Once physically erased, its endpoints return 404. Foreign owners cannot read policy metadata or change/delete the conversation. The Next.js gateway exposes only these exact routes, enforces the existing same-origin policy, keeps bodies at 128 KiB and returns uncached responses.

HTTP 202 confirms a durable request, not completed physical erasure. Active inference is cancelled, pending known-unused reservations are released, and cleanup stops unfinished analyses linked to that conversation. Known usage returned during cancellation, before cleanup fences or erases the turn, is still recorded before settlement; it cannot authorize further tools or publish an answer. A vanished worker is fenced after its lease expires and conservatively charged under the existing uncertain-usage policy before erasure. Deleting a conversation does not reset daily usage limits.

Stored requests, responses, tool traces and conversation events are removed through bounded message batches and existing PostgreSQL cascades. Completed engineering analyses, their private artifacts, immutable scenarios and board revisions remain separate project records. Their conversation foreign key becomes null after erasure, while their scenario/input/revision provenance remains intact. A late solver completion cannot resurrect a cancelled attempt. Application erasure cannot remove data already received by a model provider or replace that provider's own data controls.

Open tabs receive a non-durable `conversation_unavailable` event with sequence zero and discard the unavailable conversation without advancing the durable event cursor. In-flight submission responses are checked against the selected conversation before use, so an actual delayed response cannot restore erased message cards. Deletion feedback uses a status notice rather than an error alert.

## Turn publication and logout

Turn completion refreshes and locks the actor, project, board, session and message in that order before checking cancellation, visibility and the saved revision. Revision checks include the actual board ID, not only its revision number, before initial context construction, tool continuation and final publication. Metadata discovery alone grants no scope. Parent rows use PostgreSQL `FOR NO KEY UPDATE`: their IDs remain stable while ordinary foreign-key key-share checks, such as creation of another conversation, can proceed. Completion never holds a session lock while waiting for its parent board. Retention keeps its existing nonblocking project/board/session order.

Enqueue takes the actor lock before the session. Logout takes that same actor lock, locks the owner's active sessions before settling any shared quota rows, and cancels queued turns or requests cancellation of running turns in the same database transaction that revokes edit approvals and erases preview bodies. Thus a previously admitted in-flight turn cannot escape the logout scan and later create a draft. Running provider work still uses cooperative cancellation and the existing known/uncertain billing settlement rules; logout does not manufacture a completed answer or a zero-cost cancellation. Existing conversations and provider consent remain available after a later login, with a new prompt required to start another turn.

Logout never publishes retention-extending events into an already hidden/expired conversation. Its deadline and visibility remain unchanged. Completed project analysis/history retention remains independent of conversation logout and erasure.

Migration `20261115_0033` adds a database-maintained consent generation. Revocation/regrant, recipient changes and restoration of an unavailable conversation invalidate older model origins permanently. Heartbeat locks and rechecks its message before renewal; an expired running lease cannot be extended or publish a late answer. Usage events may record known usage after cancellation, but cannot revive an expired conversation by extending its deadline.

Model draft receipts retain bounded origin IDs/digests/model metadata separately from conversation bodies. Unpublished drafts lose effective read/approval/commit access immediately when their source becomes unavailable. A durable indexed cursor scans at most the configured cleanup batch of retained model receipts per pass, skipping busy parent/preview rows and revisiting them on wrap. It erases unavailable unpublished bodies and revokes outstanding grants. Committed board audits keep their independently approved source snapshot and remain inspectable/recoverable after the conversation and tool trace are physically removed. The heartbeat includes `model_draft_sources_scanned` and `model_draft_sources_erased`; it never contains prompts or credentials. See [PROPOSALS.md](PROPOSALS.md) for source authority and schemas.

## Cleanup worker

The `assistant-retention-worker` Compose service polls PostgreSQL and accepts Redis wake hints. The queue carries only IDs and does not own the deletion state. Its controller is re-executed with database/queue/resource policy settings; inference, authentication-signing and object-store credentials are excluded. It needs no model API key or ngspice executable. An optional `ASSISTANT_RETENTION_DATABASE_URL` supports a separately configured database role; that role must permit the parent/session/job locks, quota settlement and cascade operations exercised by the verifier.

Configuration in `server/.env.example`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `ASSISTANT_RETENTION_DEFAULT_DAYS` | 30 | New-conversation period. |
| `ASSISTANT_RETENTION_MAX_DAYS` | 365 | Maximum owner-selected period. |
| `ASSISTANT_RETENTION_CLEANUP_BATCH` | 50 | Maximum conversations processed in one sweep. |
| `ASSISTANT_RETENTION_MESSAGE_BATCH` | 100 | Maximum message/work records handled per conversation pass. |
| `ASSISTANT_RETENTION_INTERVAL_SECONDS` | 30 | Periodic sweep interval; deletion wakes can trigger earlier work. |

Cleanup takes project, board and session locks in that order without waiting on busy parent/session rows. It rechecks eligibility under the locks. Active message/job records and referenced terminal jobs are fenced and locked before settlement or foreign-key detachment. A live lease delays physical erasure; expired leases are settled conservatively, rather than permitting an old worker to publish a new result. Message batches commit atomically. Failed records are rolled back, marked with a fixed `retention_cleanup_failed` code and deferred so they cannot indefinitely starve later records. Indexed deletion/expiry branches are limited before merging candidates, rather than sorting an unbounded history table.

Deploy the matching migration, API and workers before the client:

```powershell
docker compose up -d --build api assistant-worker analysis-worker assistant-retention-worker client
docker compose exec -T api .venv/bin/python -m alembic check
```

Monitor `pcb:assistant:retention:heartbeat` in Redis. It contains the last successful sweep time and aggregate counts, never conversation text. A running container alone does not prove cleanup is healthy. Investigate a missing/stale sweep timestamp, nonzero failed counts or a growing deletion backlog. Metadata-only inspection can use:

```sql
SELECT session_id, expires_at, deleted_at, cleanup_after, cleanup_error
FROM assistant_sessions
WHERE deleted_at IS NOT NULL OR expires_at <= now()
ORDER BY COALESCE(deleted_at, expires_at), session_id
LIMIT 100;
```

Do not manually delete active records or reset quota counters to make a queue appear empty. Restore healthy workers/database access and let the fenced lifecycle settle them. Backup, database recovery and model-provider retention are separate operational policies; this application-level erasure mechanism does not make claims about those copies.

## Reproduction

From `server`, against the local stack:

```powershell
.venv/Scripts/python.exe tools/verify_conversation_retention.py
.venv/Scripts/python.exe tools/verify_conversation_retention.py --vanished-solver
.venv/Scripts/python.exe tools/verify_browser_conversation_privacy.py
.venv/Scripts/python.exe tools/verify_turn_publication.py --browser
.venv/Scripts/python.exe tools/verify_model_drafts.py --browser
```

The database checks create isolated owned QA data, refuse active workloads, temporarily pause only idle local workers and restore them in `finally`. They exercise legacy preservation, owner isolation, strict acknowledgement, unchanged deadlines on reads, expiry, real trace erasure, known/uncertain quota settlement, competing parent locks, duplicate sweeps, commit rollback and bounded deletion. A genuine completed ngspice result/artifact must survive conversation erasure; queued and claimed-then-vanished linked work must be cancelled, and a late completion must be rejected. The vanished-request state is explicit fault injection without a paid inference call; its quota charge is an uncertainty estimate, not measured provider usage.

The privacy browser pair selects retention before submitting a real stored request with inference paused, changes policy, reviews deletion on desktop/narrow screens, checks keyboard/accessibility and clears another live tab. It delays delivery of a genuine second HTTP response until deletion, then proves the erased conversation cannot reappear. Its queued-logout case submits a real pending turn, logs out from another tab and inspects the cancelled history after login; PostgreSQL checks prove both daily token reservations were released with no usage charged. No server response or model answer is fabricated. Ordinary suites skip these checks unless their worker-managing wrapper enables them explicitly. QA boards/engineering records remain available for inspection; privacy-case conversations are requested for erasure, while the cancelled logout conversation remains retained for owner inspection.

The turn-publication verifier uses explicit controlled running records, never pending provider work, to prove actual PostgreSQL parent waits, session availability during those waits, stale/cross-board revision rejection, cancellation, consent revocation, deletion, logout and compatible foreign-key admission. Its optional browser case verifies cross-tab logout of a running conversation. These are concurrency/fault-injection tests without inference; they do not substitute for successful provider evaluation or model draft admission.

Requested proposal calculations retain their exact scenario reference/input hash, paired evidence and ordered case acknowledgements in the independent committed transaction audit. Deleting the source conversation erases its draft authority and trace bodies under the existing lifecycle; it does not erase the committed engineering audit or the separately saved scenario. Protected undo may request fresh calculations only from inputs saved for its exact current revision, including inputs explicitly reviewed and reused through the normal scenario workflow. The saved-revision post-check worker loads immutable scenario inputs independently of conversation history. `verify_proposal_analyses.py --browser` verifies actual conversation deletion followed by explicit scenario reuse, fresh undo review/approval and recalculated saved results; no provider inference is substituted.
