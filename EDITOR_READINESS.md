# PCB editor readiness audit

Audit date: 2026-10-16. Final implementation commits and verification results are recorded below.

This milestone covers the agreed editor work: canonical synchronization, history and conflict recovery, draft validation and connectivity, routing and canvas editing, controls and responsive accessibility, account settings, and replacement of the crowded deletion lists. AI, expanded simulation, and broader project workflows remain subsequent milestones.

## Acceptance evidence

| Requirement | Implementation and evidence |
| --- | --- |
| Canonical client/server synchronization | `server/src/server/services/pcb_service.py` applies domain commands to immutable revisions and returns canonical geometry, connectivity, and findings. Commits lock the board, check the base revision, bind retry IDs to the original request, and reject reused operation IDs. `client/scripts/test-session-workflow.mjs` checks preview/commit parity, persistence, idempotent retries, stale revisions, and stable component/terminal identities. |
| Reliable local drafts and saved history | IndexedDB transactions complete before recovery backup is acknowledged. Per-tab leases, generation markers, and per-board write queues prevent cloned tabs and delayed writes from resurrecting discarded drafts. Unit tests cover these mechanisms. Browser tests cover unsaved reload, saved Undo/Redo, ordered large saves, partial failures, edits during saving, exact retry after uncertain outcomes, and recovered history with newer remote edits. |
| Explicit conflict recovery | Stale drafts remain guarded until the user reviews replay or discards them. Overlapping entities are identified; replay is previewed against the latest canonical revision and becomes a reversible local step before explicit save. Browser tests exercise separate contexts, reload during conflict, overlapping edits, and create/rename replay. An unsafe recovered inverse never overwrites a newer overlapping remote edit. |
| Draft validation and physical connectivity | Authoritative preview evaluates the unsaved command batch. Stale preview responses are ignored; overlapping previews coalesce and rate-limited requests honor Retry-After. Structural errors prevent saving; reviewable DRC/ERC findings remain available on saved revisions. Domain tests cover opens, shorts, widths, clearances, via spans, pads, cutouts, keepouts, zone holes, priorities, and multilayer connectivity. Live workflows verify findings, navigation, zone fill, and persistence. |
| Routing and canvas editing | Routing uses integer nanometres, exact copper anchors, selectable 45/90-degree bends, alternate bends, selected net/layer, clearance preflight, and through-via layer transitions. Components expose move/rotate/flip/lock/property actions. Outline vertices, graphics, and declarative zones are editable. Unit and live browser tests verify geometry, cancellation, editing, save, and reload. |
| Crowded deletion controls | The canvas eraser handles tracks, vias, graphics, and zone edges. Selection provides focused inspection/removal, and an object finder returns bounded search results. Browser tests verify erase, Undo, Redo, save, and reload; hit-testing and search unit tests cover supported objects and visibility. |
| Controls, responsive layout, and accessibility | Save remains reachable while the tool group scrolls. Narrow screens retain the canvas and a details toggle. Panels support keyboard navigation; command search, visible focus, skip navigation, and explicit component actions support keyboard and pointer workflows. Status messages stack without overlap. Live tests check narrow layout, focus, large lists, command interactions, conflict dialogs, and automated accessibility in settings and editor panels. Recovery notices have a separate accessibility and layout assertion. |
| Account-synced settings | The settings page manages theme, save mode, grid default, and routing angle. Authenticated typed partial updates use an atomic database upsert and database constraints. Changes refresh open sessions without leaking between accounts. Defaults are safe, and unconfirmed save preferences disable autosave. Unit and live tests cover persistence, independent sessions, account isolation, concurrent first writes, and editor defaults. |
| Secure, bounded operation | Editor and settings mutations check request origin at the browser-facing API. Backend board access is scoped to the authenticated owner; settings cannot select another user. Streaming body limits precede JSON parsing, domain commands validate input, and Redis budgets preview work across workers. Live security tests verify foreign-account denial, missing credentials, cross-origin denial, and unchanged state after rejected writes. Unit tests cover body limits, request budgets, serialization, and structural invariants. |
| Scalable editor work | Spatial indexes filter copper candidates; connectivity/fill work is shared within each evaluation. The canvas culls offscreen objects, reuses its backing buffer, and batches copper drawing. Net and issue lists are searchable and paged. Save requests are bounded by both operation count and UTF-8 bytes. The canvas benchmark exercises 10,000 traces, 2,000 vias, 1,000 terminals, and 500 synthetic component instances. |

## Verification commands

Run from the repository root unless a working directory is shown:

```text
docker compose up -d --build api storage-worker client
docker compose ps
server: uv run python -m unittest discover -s tests -q
client: npm test
client: npx tsc --noEmit
client: npm run lint
client: npm run test:session
client: npx playwright test
client: npm run benchmark:canvas
client: npm audit --omit=dev --json
client: npm audit --json
docker compose exec -T api uvx pip-audit --path /app/.venv/lib/python3.11/site-packages --skip-editable --progress-spinner off
git diff --check
```

The browser tests use installed Chrome against the local Docker stack, create isolated accounts/projects, and exercise persisted HTTP and rendered canvas workflows. The dense canvas benchmark substitutes synthetic board geometry to measure rendering; its timings are a local observation rather than a server-capacity guarantee.

## Supported limits and recovery boundaries

- Each commit accepts at most 1,000 operations and 8 MiB. The client saves larger drafts in ordered revisions and reports partial success without discarding the remaining draft.
- Preview/rebase accepts at most 10,000 operations and 32 MiB. Above that limit, live validation pauses and the UI explains the limit. Conflicted drafts remain local and downloadable.
- Through vias are supported. Unsupported blind/buried spans are rejected by canonical commands.
- Local recovery depends on browser storage and a secure context with Web Locks. Storage failures produce warnings; the user must keep the tab open until server save succeeds.
- Reload reconstructs a pending draft as one Undo group. A newer overlapping remote change or an unavailable inverse preview can prevent restoration of the earlier Undo group; the latest saved content remains intact and the UI explains the condition.
- Import fidelity reports remain attached to descendant revisions. Curved KiCad board edges use an explicitly reported approximation; unsupported imported semantics are reported.

## Security scan disposition

`npm audit --omit=dev --json` reports zero runtime vulnerabilities. The complete dependency scan reports five high-severity entries in one development-only lint chain: `eslint-config-next` → `@next/eslint-plugin-next` → `fast-glob` → `micromatch` → `braces`.

The installed Python runtime initially reported 17 advisories across PyJWT 2.13.0 and urllib3 2.7.0. The dependency floor and frozen lockfile now require PyJWT 2.15.1 and constrain urllib3 to at least 2.8.0. Both API and storage-worker images were rebuilt and verified with those versions. `pip-audit` against the API's installed third-party packages now reports no known vulnerabilities; the first-party editable `server` package is excluded from that advisory scan and is covered by application tests and code review. The security changes are described in the [PyJWT changelog](https://pyjwt.readthedocs.io/en/stable/changelog.html) and [urllib3 2.8.0 release](https://github.com/urllib3/urllib3/releases/tag/2.8.0).

[GHSA-vfj7-8cjw-p6xm](https://github.com/advisories/GHSA-vfj7-8cjw-p6xm) affects braces through 3.0.3 and lists no patched version as of this audit. The affected glob patterns are developer-controlled lint configuration, and the production Docker runtime installs dependencies with `npm ci --omit=dev`. No arbitrary user input is sent to this lint path. Track the upstream fix; the suggested forced downgrade to an older Next ESLint configuration is not an appropriate fix for this Next.js build.

## Final run

All acceptance rows above were checked against the current implementation and the following terminal results. The editor milestone is complete within the documented support boundaries.

| Check | Result |
| --- | --- |
| Production build | API, storage worker, and client images built and started successfully. API and Redis are healthy; client and worker are running. |
| Database migration | Live PostgreSQL reports `20261012_0012 (head)`. |
| Backend tests | 174 passed, including token parsing/signature/expiry/type regression tests. |
| Client unit tests | 101 passed. |
| Static checks | TypeScript and ESLint passed; staged diffs pass `git diff --check`. |
| Authenticated session workflow | Passed against the patched runtime, including coordinated renewal, canonical preview/commit parity, conflicts, structural save gating, settings, and logout. |
| Installed Chrome workflows | All 33 passed in 5.9 minutes against the final local Docker stack. Includes the new storage-failure, keyboard command/focus, and authorization/origin cases. |
| Runtime dependency advisories | npm production dependency scan: zero. Installed Python third-party dependency scan: zero. Development-only lint-chain disposition is recorded above. |
| Dense canvas benchmark | Passed its copper pixel check. For 13,000 copper objects and 500 synthetic component instances: overview median 7.7 ms across 3 draws, zoomed median 1.3 ms across 14 draws. These are local rendering measurements. |
| Visual check | Inspected the captured unconfirmed-save screen; error and recovery messages remain readable without overlap. |

Final reviewed implementation batches:

- `49c357d` — patched JWT/HTTP dependencies, frozen security floors, and token regression coverage.
- `6b91ead` — restored command focus and Escape behavior, exposed unreadable local drafts, and added live command, storage, and security workflow checks.

Earlier reviewed batches implement the synchronization, history, conflict, routing, validation, zone, settings, eraser, accessibility, and performance work identified in the acceptance table. Existing user-owned files under `docs/` were preserved and excluded from these commits.
