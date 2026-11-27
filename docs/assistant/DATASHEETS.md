# Datasheet retrieval and catalog work

The isolated retrieval boundary, project-owned document/parse jobs, bounded page storage/API, editor document/page review and durable reviewed specification history/API are implemented. A07 remains open: the human review/catalog UI, field-filtered lookup, catalog search/comparison and model tools. See `PARSING.md` for the parser controls and `SPECIFICATIONS.md` for reviewed provenance/publication. Downloaded bytes never become verified component ratings automatically.

## Source policy

`DocumentSource` is an explicit operator-supplied policy with a stable source ID, label and up to 16 exact DNS hosts. Each host has allowed directory prefixes and optional exact query-key names. There is no built-in trusted vendor, wildcard suffix match or arbitrary model `fetch_url` operation. `server/tools/fixtures/document_source.example.json` is an opt-in QA example; importing the retrieval modules does not install it.

URLs require HTTPS, a permitted host/path and the default HTTPS port. Credentials, fragments, control characters, backslashes, traversal, nested escapes and unapproved query keys are rejected. Relative redirects are resolved and authorized again before DNS or connection. A redirect cannot grant trust to another host or path. Configuration includes no authentication headers, API keys or caller cookies.

All DNS answers must be public addresses; mixed public/private answers are rejected. Loopback, link-local, reserved, multicast, mapped IPv4 and known IPv6 transition addresses are excluded. The HTTPS connection uses a numeric validated address, verifies that peer, and retains the original approved hostname for SNI/certificate validation. It performs no second hostname resolution or environment-proxy lookup. It uses the system certificate trust store, with certificate and hostname checks enabled. See the [Python HTTPSConnection contract](https://docs.python.org/3.11/library/http.client.html) for the underlying transport and TLS behavior.

Source policy is an operator trust decision. Host/prefix approval must identify the actual publisher's document route; it does not establish an MPN match or validate document claims. `ASSISTANT_DOCUMENT_SOURCES_JSON` is a bounded JSON array of these policies, defaulting to `[]`; the registry permits at most 32 distinct source IDs and 65,536 UTF-8 bytes. API and worker configuration is validated at startup. Recreate both services when approval changes. Public-address validation supplements the worker's egress policy; it does not configure host routing or deployment firewalls.

## Execution and output

`fetch_document(source, url, limits=..., check=...)` requires Linux and starts an isolated Python child process group with a fixed environment containing no provider, database, authentication, object-store or proxy credentials. Interpreter isolation and disabled bytecode writes prevent environment Python settings and cache writes from changing execution. The caller's async `check` runs before execution, during process polling and before accepting results. Cancellation and timeout terminate, kill if necessary, and reap the child before temporary files disappear.

The child applies address-space, CPU, output-file and descriptor limits. The parent enforces the overall wall deadline, including DNS and TLS. Socket timeouts independently bound individual operations. The `document-worker` Compose service runs the controller as nonroot with read-only root, dropped capabilities, bounded memory/CPU/PIDs/tmpfs and public egress; the standalone verifier below uses those controls too. The retrieval child does not parse PDF structure. The separate parser boundary in `PARSING.md` does not execute embedded PDF code or grant source text engineering trust.

| Limit | Default | Allowed range |
| --- | --- | --- |
| `wall_seconds` | 30 | 1–120 |
| `socket_seconds` | 5 | 1–15 |
| `cpu_seconds` | 10 | 1–30 |
| `memory_bytes` | 256 MiB | 128 MiB–1 GiB |
| `document_bytes` | 16 MiB | 1 KiB–32 MiB |
| `redirects` | 3 | 0–5 |

Only HTTP 200 with one `application/pdf` content type and an actual `%PDF-` prefix is accepted. This is a transport/header check, not a claim that PDF structure is valid. Compressed content, ambiguous transfer framing, duplicate length fields, oversized headers/bodies and incomplete declared bodies are rejected. Reads remain bounded when the server omits Content-Length. Remote response bodies and exception logs are never returned as failure diagnostics; callers receive fixed error codes.

The result contains exact bytes and a `datasheet_fetch/1` receipt, published in `datasheet_fetch.schema.json`. It records source ID/policy digest, fetcher-source digest, original/final URLs, redirects, UTC fetch time, SHA-256, byte count, PDF content type, public peer and bounded unambiguous ETag/Last-Modified metadata. Its only status is `unparsed`. The controller validates the receipt and rechecks the byte hash, source policy, URLs, size and fetcher digest before returning. Text/metadata remain untrusted data, never system instructions or a source of mutation authority.

The catalog contracts and owned source binder in `SPECIFICATIONS.md` bind review input to this exact document hash, document revision/page/section, manufacturer and exact MPN/package identity. They preserve units, typical versus guaranteed versus absolute-maximum semantics and operating conditions; missing or ambiguous fields stay explicit. Durable catalog publication, review/withdrawal APIs and canonical history are implemented; the human review/catalog UI and model tools remain pending. Successful retrieval alone cannot satisfy `get_component_specs` or prove a thermal/electrical limit.

## Durable project library

Migration `20261022_0022` adds `datasheet_jobs`, ordered `datasheet_events` and accepted-request daily counters. Documents belong to the current project owner and their submitting owner, independently of a conversation or board revision. Board-scoped routes resolve the project on the server; a library can be inspected from another owned board in that project. Current board identity does not make a retrieved document applicable to any component.

| Method and path | Behavior |
| --- | --- |
| `GET /assistant/boards/{board}/document-sources` | Owned source registry, policy digests and maximum PDF size. |
| `POST /assistant/boards/{board}/documents` | `{ "client_request_id": "UUID", "source_id": "approved-source", "url": "approved-https-url" }`; returns HTTP 202. |
| `GET /assistant/boards/{board}/documents` | Bounded project metadata history, `limit` and owned `before` cursor; receipt bodies omitted. |
| `GET /assistant/documents/{id}` | Owned status and exact completed receipt. |
| `POST /assistant/documents/{id}/cancel` | Cancel queued work immediately or request cancellation of the active child. |
| `GET /assistant/documents/{id}/events` | Ordered audit with `after`, `limit` and `complete`. |
| `GET /assistant/documents/{id}/artifact` | Private integrity-checked PDF attachment; never an inline HTML/document rendering. |

Every route checks authentication and current project ownership. Job routes additionally require the submitting owner. The Next.js gateway exposes only these exact paths, enforces the existing same-origin policy, keeps JSON requests at 128 KiB and streams PDF attachments with the correct MIME type, safe filename, hash ETag and `nosniff`. Responses are uncached. The gateway never forwards provider/storage credentials to the browser.

If the shared Redis admission/security state is unavailable, the API returns a sanitized HTTP 503 with Retry-After instead of executing an unverified request or exposing a dependency traceback. A verified exhausted counter remains HTTP 429. The outage boundary does not introduce an in-memory limiter or bypass shared admission.

Admission locks user, project and job parents in a consistent order, rechecks idempotency after locking and reserves the maximum possible PDF bytes. A duplicate request ID with unchanged input returns its original job without another reservation or daily charge; changed input returns 409. Defaults permit two active jobs per user, four per project, 100 accepted logical requests per UTC day per user/project, 512 MiB retained/reserved per user and 256 MiB per project. These settings, rate limits and download concurrency are independently configurable through the `ASSISTANT_DOCUMENT_` variables in `server/.env.example`. Completed bytes count toward storage admission whether staged or archived. Cancelled/failed jobs release their byte reservation. Accepted-request daily counts are admission counts, not measured vendor traffic, and are not reset by cancellation or project deletion.

Redis only wakes the controller; PostgreSQL polling remains authoritative. Claims use nonblocking parent/job locks, bind the source-policy snapshot and attempt, and use the tighter saved/current resource limits. Removed/changed approval prevents execution/publication. Live checks stop cancelled or no-longer-owned work. Completion rechecks lease, attempt, ownership, approval, byte/hash/receipt binding and reserved size before atomically publishing bytes and the completed audit. Expired leases fail explicitly and release reservations; they do not blindly retry a potentially changed publisher URL. A new explicitly submitted request can retrieve again. Late/superseded completion cannot add a PDF or rewrite the receipt.

The retrieval controller is re-executed with database/queue/document policy only, excluding authentication-signing, inference and object-store credentials. Its child also excludes database credentials. The completed PDF is initially staged transactionally in PostgreSQL, with deferred loading so history/claims never materialize its bytes. The existing storage worker's `DocumentArchiveService` transfers the outbox to private S3, uses attempt fencing and retry backoff, and clears staging only after successful upload. Storage outages preserve staged bytes. Uploads racing project deletion enqueue object cleanup even if a prefix sweep already ran. Keys remain under the existing `projects/{project_id}/` cleanup prefix. Documents/receipts are project engineering records; conversation erasure does not remove them.

Downloads have bounded concurrency/size, release database connections before remote reads and recompute the exact byte hash. Missing/corrupt objects return explicit errors; their receipt is retained and the artifact is marked unavailable. A historical PDF larger than the current read cap is rejected explicitly. No remote response or successful PDF is substituted after a failed retrieval.

Deploy migration/API, retrieval controller, archival worker and gateway together:

```powershell
docker compose up -d --build api document-worker storage-worker client
docker compose exec -T api .venv/bin/python -m alembic check
```

Monitor `pcb:documents:heartbeat` for its update time, last successful database poll, approved policy digests and fetcher version. Allow for the bounded active retrieval duration when evaluating poll age. Worker-container presence alone does not prove progress. Investigate expired running leases, pending backlog and failed archive status; restore the dependency and let fenced recovery/outbox retry operate instead of resetting reservations or usage counters.

Storage access checks must distinguish API authentication from bucket exposure. [Cloudflare R2 public access](https://developers.cloudflare.com/r2/buckets/public-buckets/) can use an independently enabled `r2.dev` or custom domain. An authentication rejection at its S3 API does not establish that those domains are disabled. The verifier records these as separate results. With operator-only `CLOUDFLARE_API_TOKEN` settings-read access, it queries both [managed-domain settings](https://developers.cloudflare.com/api/resources/r2/subresources/buckets/subresources/domains/subresources/managed/methods/list/) and [custom-domain settings](https://developers.cloudflare.com/api/resources/r2/subresources/buckets/subresources/domains/subresources/custom/methods/list/), requiring exact disabled booleans; credentials are sent only to the official API, with redirects disabled. Keep this audit credential out of deployed service environments. Without settings access it records `not_verified`, which cannot satisfy the production privacy gate. Known enabled public domains fail the check.

Use `--require-private-bucket` for automated release verification, or obtain equivalent authoritative dashboard evidence of both settings. Also review the bucket's object lifecycle/retention configuration: a missing previously uploaded QA object was observed on resume and its cause is not established. The application reports that copy unavailable while retaining its exact receipt; this does not prove the deployment's intended retention policy.

The [2026-11-27 authenticated dashboard observation](evaluations/r2-privacy-20261127.json) matches the configured account and bucket, confirms no assigned custom domain and a disabled public development URL, and records the sole enabled seven-day incomplete-upload abort rule. No completed-object expiration or bucket-lock rule is configured. No setting was changed. The fresh object verification separately rejects anonymous S3 API reads. This is current dashboard evidence; the optional management-API check continues to report `not_verified` without its operator credential, and does not substitute this file for an API response.

## Reproduction

The editor's Assistant tab exposes **Documents** independently of inference consent or a conversation. The project library lists approved source locations and the configured byte cap, accepts an explicit PDF URL, and shows bounded retrieval history with newer/older paging. Inspection includes status, cancellation, storage availability, immutable receipt hashes/redirects/publisher metadata and ordered audit events. Closing the dialog stops its readers and downloads; source text is rendered as escaped text, never embedded PDF content or privileged instructions. It does not save a dirty board or claim revision applicability.

An interrupted retrieval submission retains its request identity while the dialog remains mounted, including close/reopen, so retrying unchanged input checks the original saved request. Changing input creates a new intent. Browser navigation/reload starts a new dialog; inspect history before deliberately submitting again. Downloads pass through the authenticated gateway and independently verify the recorded size, PDF prefix and SHA-256 before saving a blob. Failed or missing copies retain their receipt and expose no replacement document. A retrieved PDF is prominently labeled unparsed, with no verified component identity, rating or board applicability.

From the repository root, build the server image, then run the actual network/resource verifier without application credentials:

```powershell
docker compose build api
docker run --rm --init --read-only --memory 384m --cpus 1 --pids-limit 32 --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,size=64m pcb-api .venv/bin/python tools/verify_document_fetch.py --source tools/fixtures/document_source.example.json --url https://www.ti.com/lit/ds/symlink/lm317.pdf
```

The [explicit manufacturer PDF](https://www.ti.com/lit/ds/symlink/lm317.pdf) is QA input supplied to this command, not application catalog seed data. The verifier checks actual HTTPS bytes/digest, a real undersized byte cap, cancellation of an actual child, PID environment exclusion, and no remaining child. A separate declared process fault injects a child that ignores SIGTERM and stalls; the real deadline must escalate to SIGKILL and reap it. No network response, model answer or reviewed specification is fabricated.

For manual retrieval, `server/tools/retrieve_datasheet.py --source <policy.json> --url <approved-url> --output <new-directory>` uses the same child boundary and writes `document.pdf` followed by `receipt.json`. Run it inside a similarly isolated Linux server container with an explicitly writable destination. It refuses an existing output directory and prints only the receipt. A directory under a container's `/tmp` disappears when that container is removed; use the authenticated job API for durable ingestion.

With that exact publisher path explicitly configured in the local service registry, run from `server`:

```powershell
.venv/Scripts/python.exe tools/verify_document_jobs.py --source-id texas_instruments --url https://www.ti.com/lit/ds/symlink/lm317.pdf --browser
```

This creates owned QA accounts/projects, refuses an active document workload, temporarily pauses the idle local retrieval worker for deterministic lifecycle/SQL faults, and always restores it. Checks cover strict source authority, ownership, concurrent idempotency, active/storage/daily admission, cancellation, vanished leases, policy revocation, rollback, paging/audit, actual worker retrieval and private object-store archival/readback. Declared claimed/vanished states do not manufacture successful retrievals. Chrome checks the real authenticated gateway, PDF bytes/hash/type/disposition, no-store/nosniff, ownership/origin rejection and request limits. Only the new QA login is forwarded to the browser process; application keys are excluded. No inference runs, no retained PDF is replaced and no specification is marked verified. The separate specification review UI remains an A07 task.

Add `--browser-library` to exercise the actual editor library. The queued phase runs with the idle worker paused, commits a real UI submission, deliberately loses only its response delivery, reopens/retries the unchanged intent and cancels the same job through the UI. The completion phase runs after the worker is restored, submits a fresh actual PDF retrieval, waits for private archival, inspects the receipt/audit and downloads matching bytes. A declared one-time delivery corruption verifies client-side rejection; the saved server object remains unchanged. Desktop/mobile layout, keyboard focus, close/reopen history and scoped accessibility checks run against the production client. This flag can be combined with `--browser` for the separate gateway assertions. Both phases must pass; skipped tests for the other phase are not counted as coverage.
