# Browser identity changes and cached views

The application uses the origin-wide `pcb-session-v1` Web Lock for cookie-changing sign-in, registration, logout and refresh calls. Normal requests use shared locks; identity changes and refresh use exclusive locks. `pcb-session-generation-v1` in local storage holds only an opaque generation UUID. Identity calls persist a new generation before sending the cookie-changing request. Requests queued under an earlier generation cannot renew or replay across that boundary. Server authentication and project ownership remain authoritative for every request.

The root `SessionBoundary` wraps the complete theme/application subtree. When another same-origin tab changes the generation, it synchronously unmounts cached project, editor, catalog, recovered-input and other application views before waiting for the shared session lock. The old DOM is removed, including open modal dialogs; this is not a hidden copy of the prior application. A loading status keeps the main landmark intact. After the exclusive identity call finishes, the tab performs a full navigation to `/`, letting ordinary authenticated workspace loading select the current account. It does not restore the old board URL, replay a command, submit an intent or reuse a client-router snapshot.

The initiating tab emits a local acknowledgement after persisting its generation. Its normal sign-in/logout result and validation-error UI remains responsible for navigation; a later focus check does not mistake its own attempt for an external account change. Other tabs still invalidate conservatively even when the credential attempt fails, then load whichever account is actually authenticated. Refreshes within the same identity do not change the generation.

Storage events trigger the immediate check. Focus, page-show and visibility events recheck the captured generation when a document resumes or missed an earlier event. Clearing the generation/storage also invalidates a previously captured generation. Storage events for unrelated keys do not discard views. This protocol requires identity operations to use `browserSessionFetch`; direct cookie manipulation outside the application cannot provide its generation notification.

If storage cannot be read or the lock cannot be obtained, cached views stay unmounted. **Check current session** explicitly retries coordination; it never restores the old subtree. A disposed observer aborts its pending lock wait and cannot navigate later. Initial storage errors update after effect setup, while actual browser identity events use the narrowly scoped synchronous React update. The browser's [storage-event semantics](https://developer.mozilla.org/en-US/docs/Web/API/Window/storage_event), [Web Locks coordination](https://developer.mozilla.org/en-US/docs/Web/API/Web_Locks_API) and React's [external-event synchronous update](https://react.dev/reference/react-dom/flushSync) contracts explain those choices.

View invalidation does not erase project records or authorized downloads. Submitted catalog copies retain the server-side owner/project/board, logout, deletion and expiry rules in [SPECIFICATIONS.md](SPECIFICATIONS.md). Remaining command recovery and unpublished-draft lifecycle work is tracked in [TICKETS.md](TICKETS.md). The view boundary supplements backend ownership checks and queued-request guards; it does not grant an account access to an earlier account's objects.

Existing open tabs must reload once after deployment to receive this observer. A newly deployed bundle cannot retrofit listeners into an already delivered client document.

## Verification

Six controller tests cover invalidation before lock settlement, single navigation, local acknowledgement, disposal, initial/late storage failures, lock failure and explicit retry without restoring old views. The existing coordinator tests cover concurrent reads, refresh rotation, generation rejection, cookie-change admission and non-authentication failures.

Run the actual source-bound two-account browser workflow from `server`:

```powershell
.venv/Scripts/python.exe tools/verify_catalog.py --source-id texas_instruments --url https://www.ti.com/lit/ds/symlink/lm317.pdf --case tools/fixtures/spec_lookup_review.example.json --alternate-mpn LM317KCS.A --browser-session-boundary
```

The opt-in verifier archives and parses the actual publisher PDF, publishes the supplied source review, prepares an unsubmitted source-bound request and creates an isolated second account/workspace. In one tab it opens the verified exact saved input. Another tab signs out through the real UI; the test fetches the actual successful logout response and delays only its delivery. It requires the first tab's source input/dialog/canvas to be absent from the DOM while the exclusive lock is still held, with navigation waiting behind a shared lock. Mobile accessibility and overflow are checked on that waiting screen. After release, the original tab must navigate to authentication. A failed local credential attempt must preserve its own error UI; a real successful second-account login must load that account's workspace in both tabs. Original request inspection/execution and the original board remain inaccessible under the new account. No successful response is fabricated, no engineering claim is inferred from the source, and no inference call is made.

Native catalog, document, extraction, cancellation, privacy and analysis-evidence browser wrappers share `server/tools/browser_qa.py`. It captures child diagnostics and redacts complete cookie/authorization lines before printing, including escaped errors and timeout output. Failed assertions still fail the verifier. Playwright JSON, screenshots and traces remain local untracked artifacts; raw trace/report data can contain QA session credentials and must not be published as console logs.

Verifier console output escapes Unicode characters that the active Windows pipe encoding cannot represent. This preserves browser exit status and assertion details while retaining authentication-header redaction; local report/trace content is unchanged.
