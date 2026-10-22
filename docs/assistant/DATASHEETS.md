# Datasheet retrieval and catalog work

The isolated PDF retrieval boundary is implemented. A07 remains open: this is not yet a catalog service, an HTTP ingestion endpoint or a model lookup tool. Source registry/ownership, durable document jobs/private storage, bounded parsing, reviewed specification versions, catalog search/comparison and their browser workflows still need implementation. Downloaded bytes never become verified component ratings automatically.

## Source policy

`DocumentSource` is an explicit operator-supplied policy with a stable source ID, label and up to 16 exact DNS hosts. Each host has allowed directory prefixes and optional exact query-key names. There is no built-in trusted vendor, wildcard suffix match or arbitrary model `fetch_url` operation. `server/tools/fixtures/document_source.example.json` is an opt-in QA example; importing the retrieval modules does not install it.

URLs require HTTPS, a permitted host/path and the default HTTPS port. Credentials, fragments, control characters, backslashes, traversal, nested escapes and unapproved query keys are rejected. Relative redirects are resolved and authorized again before DNS or connection. A redirect cannot grant trust to another host or path. Configuration includes no authentication headers, API keys or caller cookies.

All DNS answers must be public addresses; mixed public/private answers are rejected. Loopback, link-local, reserved, multicast, mapped IPv4 and known IPv6 transition addresses are excluded. The HTTPS connection uses a numeric validated address, verifies that peer, and retains the original approved hostname for SNI/certificate validation. It performs no second hostname resolution or environment-proxy lookup. It uses the system certificate trust store, with certificate and hostname checks enabled. See the [Python HTTPSConnection contract](https://docs.python.org/3.11/library/http.client.html) for the underlying transport and TLS behavior.

Source policy is an operator trust decision. Host/prefix approval must identify the actual publisher's document route; it does not establish an MPN match or validate document claims. The future source registry and ingestion APIs must preserve that distinction. Public-address validation supplements the eventual worker's egress policy; it does not configure host routing or deployment firewalls.

## Execution and output

`fetch_document(source, url, limits=..., check=...)` requires Linux and starts an isolated Python child process group with a fixed environment containing no provider, database, authentication, object-store or proxy credentials. Interpreter isolation and disabled bytecode writes prevent environment Python settings and cache writes from changing execution. The caller's async `check` runs before execution, during process polling and before accepting results. Cancellation and timeout terminate, kill if necessary, and reap the child before temporary files disappear.

The child applies address-space, CPU, output-file and descriptor limits. The parent enforces the overall wall deadline, including DNS and TLS. Socket timeouts independently bound individual operations. Deploy the controller in a nonroot container with read-only root, dropped capabilities, bounded memory/CPU/PIDs/tmpfs and public egress; the verifier below uses those controls. No PDF parser or embedded document code is executed in this batch.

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

The future catalog must bind reviewed values to this exact document hash, document revision/page/section, manufacturer and exact MPN/package identity. It must retain units, typical versus guaranteed versus absolute-maximum semantics and operating conditions; missing or ambiguous fields stay explicit. Successful retrieval alone cannot satisfy `get_component_specs` or prove a thermal/electrical limit.

## Reproduction

From the repository root, build the server image, then run the actual network/resource verifier without application credentials:

```powershell
docker compose build api
docker run --rm --init --read-only --memory 384m --cpus 1 --pids-limit 32 --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,size=64m pcb-api .venv/bin/python tools/verify_document_fetch.py --source tools/fixtures/document_source.example.json --url https://www.ti.com/lit/ds/symlink/lm317.pdf
```

The [explicit manufacturer PDF](https://www.ti.com/lit/ds/symlink/lm317.pdf) is QA input supplied to this command, not application catalog seed data. The verifier checks actual HTTPS bytes/digest, a real undersized byte cap, cancellation of an actual child, PID environment exclusion, and no remaining child. A separate declared process fault injects a child that ignores SIGTERM and stalls; the real deadline must escalate to SIGKILL and reap it. No network response, model answer or reviewed specification is fabricated.

For manual retrieval, `server/tools/retrieve_datasheet.py --source <policy.json> --url <approved-url> --output <new-directory>` uses the same child boundary and writes `document.pdf` followed by `receipt.json`. Run it inside a similarly isolated Linux server container with an explicitly writable destination. It refuses an existing output directory and prints only the receipt. A directory under a container's `/tmp` disappears when that container is removed; future durable ingestion will use authenticated private storage and database state.
