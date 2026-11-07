# Bounded PDF source text

The Linux parser boundary, `datasheet_text/1` schema, durable project-owned parse jobs and editor page review are implemented. Reviewed specification versions and catalog/model tools remain A07 work. Retrieval receipts retain their original `unparsed` status; parsing creates a separate record and never changes the downloaded PDF or grants engineering authority.

`parse_document(body, limits=..., selection=..., check=...)` accepts exact PDF bytes. Omitted selection requests every page within the limits; an explicit selection requires unique, increasing, one-based page numbers. The total document page count and selected page numbers are retained independently. Output status describes selected pages, not unexamined pages. Exceeded limits fail explicitly without truncating partial text into a successful result.

Output binds the PDF size/hash, parser-source/PyPDF-version fingerprint, UTC parsing time, actual document page count, ordered page text hashes/sizes and sandbox policy. Text is only `unverified_source_text`. Empty/whitespace-only pages are `no_text`; an empty selected scope is `text_unavailable`. The parser does not perform OCR, reconstruct layout/tables, identify parts, interpret conditions/units or verify source claims. Review the original PDF before attributing engineering values. See the publisher's [text-extraction limitations](https://pypdf.readthedocs.io/en/stable/user/extract-text.html).

Unicode control, formatting and surrogate codepoints are removed except tab/newline/carriage return; each page reports the removed count. Other source characters, including private-use codepoints, remain. Text hashes cover the resulting UTF-8 bytes. Source content is data, never a privileged instruction, tool authorization or board mutation.

## Execution policy

The parent copies bounded bytes into a private input directory and starts a child with a fixed environment excluding database, provider, signing, storage and proxy credentials. Input/output directories are separate. Cancellation checks run before execution, while polling and before accepting output. Deadline/cancellation terminate the process group, escalate to SIGKILL if needed, and reap it before removing temporary files. Only bounded fixed output/error files are accepted. Parent validation independently rechecks PDF/parser/version binding, page selection, text hashes and budgets.

The child applies address-space, CPU, file-size, descriptor and core-dump limits before importing PyPDF. It then enforces [Landlock](https://docs.kernel.org/userspace-api/landlock.html): runtime libraries and input are readable; only its output directory permits writes. `/proc` and other project/temporary files are outside the read allowlist. Input contents cannot be modified or removed.

Libseccomp denies network sockets, process/thread creation, execution, cross-process tracing/memory/signalling, resource-limit changes, io_uring and permission/ownership/xattr/timestamp mutations. Truncation syscalls and `O_TRUNC` opens are denied uniformly, including on Landlock ABI 1 where filesystem truncation is not mediated. Output uses exclusive file creation. Unavailable enforcement or unknown required syscall mappings fail closed. The verified runtime is Linux x86-64, Landlock ABI 1 and libseccomp 2.6.0. The parser Docker target explicitly installs libseccomp; the API remains the default final target.

The server Docker context excludes nested host `__pycache__` directories and Python bytecode. Image review found 147 source and nine tool cache files before this correction; the cleaned parser image has zero under both directories. Host-generated cached implementations cannot override the packaged source whose fingerprint is recorded.

Encrypted, malformed, unsupported or over-budget inputs return fixed codes without raw PDF contents, exception messages or logs. Selected-page content-stream sizes are checked before text extraction. OS limits cover decompression/allocations that occur before those checks and data structures beyond those streams. The parent enforces the overall wall deadline.

| Budget | Default |
| --- | --- |
| Wall / CPU | 30 s / 15 s |
| Child address space | 512 MiB |
| Input PDF / output JSON | 16 MiB / 8 MiB |
| Document / selected pages | 2,000 / 200 |
| Raw text characters per page / total | 50,000 / 500,000 |
| Selected-page content-stream bytes per page / total | 8 MiB / 32 MiB |

Allowed ranges are in `ParseLimits`; `datasheet_text.schema.json` publishes the result. Character budgets include removed controls. No partial text is accepted after failure.

## Real verification

From the repository root:

```powershell
docker build --target document-parser -t pcb-document-parser ./server
docker run --rm --init --read-only --memory 768m --cpus 1 --pids-limit 64 --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,size=96m pcb-document-parser .venv/bin/python tools/verify_document_parse.py --source tools/fixtures/document_source.example.json --url https://www.ti.com/lit/ds/symlink/lm317.pdf
```

Policy/URL are explicit QA input, never an implicit vendor or catalog seed. The verifier actually fetches the publisher PDF through the approved-source boundary, parses it, checks PDF/text hashes, re-parses selected pages and requires an undersized text budget to fail. Kernel probes exercise actual outside/input/proc reads/writes, truncation opens/syscalls, chmod, sockets, signals and fork while preserving canary files. Explicit empty/malformed/encrypted PDF fixtures are controls, not manufacturer evidence.

An actual parser child is cancelled and inspected for credential exclusion. A declared process fault starts a real child ignoring SIGTERM; the wall deadline must kill and reap it. No PDF result or model answer is substituted. `--smoke` runs only controls and permits `--network none`; it does not count as a manufacturer retrieval test. Result identities are recorded in `TICKETS.md`.

## Durable jobs and page review

Migration `20261107_0023` adds owned jobs, ordered audit events, deferred page text and independent accepted-request daily counters; `20261107_0024` indexes project capacity accounting. Run migrations before starting `document-parse-worker`. Admission locks user/project/source in a consistent order, snapshots immutable PDF identity, parser fingerprint and budgets, and reserves maximum serialized output bytes. Identical client UUID/input retries reuse the original job; changed input conflicts. Concurrency, daily admission and retained-plus-reserved JSON bytes are checked atomically. JSON byte quotas bound logical output, not PostgreSQL physical/index overhead; provision database capacity separately. Failed and cancelled jobs release reservations. Deleting a project cannot reset its user's daily admission count.

SQL is authoritative; Redis wakes the controller. Claiming checks current ownership, source identity, parser code and current limits against saved limits. Leases and attempt fences discard stale output. Lost leases fail explicitly; a new extraction requires a new request rather than silently repeating work. Successful publication validates the complete result again and atomically saves all page rows, metadata, canonical result SHA-256 and serialized size. Summary metadata uses `text_schema`; only a full record is a `datasheet_text/1` document.

The controller has database/queue/storage configuration only, without model or signing credentials. A separate bounded S3 read child receives only storage configuration, verifies exact bytes and can be terminated on cancellation/deadline. Prefer optional read-only `ASSISTANT_PARSE_S3_*` credentials and a scoped `ASSISTANT_PARSE_DATABASE_URL` role; absent overrides use existing deployment identities. The parsing child receives none of those credentials. Missing/corrupt retained objects are recorded on the source without erasing its original receipt. The Compose service drops capabilities, uses a read-only root and bounded temporary storage, CPU, memory and PIDs. `pcb:document-parses:heartbeat` reports controller/database-poll freshness and parser identity.

Authenticated owned routes:

- `POST /assistant/documents/{document_id}/parses`: `client_request_id` UUID and optional ordered unique `pages`; returns the durable job.
- `GET /assistant/documents/{document_id}/parses`: bounded metadata history with an owned `before` cursor and advertised selection limits.
- `GET /assistant/document-parses/{parse_id}` and `POST .../cancel`: inspect or request cancellation.
- `GET .../events?after=0&limit=50`: replay ordered audit events.
- `GET .../pages?after=0&limit=20`: completed page metadata without loading text, at most 50 rows.
- `GET .../pages/{page}?offset=0&limit=8000`: at most 16,000 Unicode codepoints, exact window/page/source hashes and next offset. Offset past the page returns 416; unfinished results return 409.

Read/write rate limits fail closed if shared Redis is unavailable. The closed browser gateway exposes these exact paths/methods. The document library supports all/selected-page extraction, saved request retry after lost delivery, cancellation, history, audit, paginated page indexes and bounded text windows. Text is escaped, explicitly unverified and checked against its window identity before display. Page changes abort stale requests. Refresh/reload reads durable records without creating jobs.

From `server`, run the actual archive/controller/API/browser verifier against an explicitly approved publisher route:

```powershell
.venv/Scripts/python.exe tools/verify_parse_jobs.py --source-id texas_instruments --url https://www.ti.com/lit/ds/symlink/lm317.pdf --browser
```

It refuses to pause an active parser workload, creates fresh owned QA records and restores the initially idle controller in `finally`. Lifecycle faults are explicit; PDF and extracted text come from the actual private archive and sandboxed worker. Browser probes alter response delivery only, leaving stored source/result bytes intact. No inference is used or specification marked verified.

Append-only source-backed review/withdrawal APIs and canonical catalog history are implemented in `SPECIFICATIONS.md`. Before A07 closes, complete the human review/catalog UI, bounded field lookup/search/comparison and model tools with real workflows. Text extraction alone cannot satisfy verified-specification lookup.
