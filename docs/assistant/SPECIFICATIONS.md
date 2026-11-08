# Reviewed source claims

The strict `component_spec/1` contracts, exact unit conversions, owned source binder, durable append-only catalog, authenticated review/history/withdrawal APIs and closed browser gateway are implemented. The editor reader and withdrawal workflow are implemented. Human review authoring/amendment/restoration forms are implemented. Exact field-filtered lookup is implemented. Bounded search/comparison and assistant tools remain A07 work. The backend workflow does not complete those pending features.

`component_spec.schema.json` describes a complete revision. `component_spec_review.schema.json` describes new-review input. Regenerate the catalog, preflight and lookup schemas from `server` with `.venv/Scripts/python.exe tools/export_spec_schemas.py`. Published JSON Schema covers structure, enumerations and sizes; server validators additionally enforce cross-field semantics, Unicode normalization, budgets, consistent bounds and database-backed source ownership/citation checks. A JSON Schema pass alone does not establish a valid review.

## Identity and authority

Manufacturer, exact MPN and package are explicit nonempty NFC strings. Case, punctuation and package designators remain significant. There is no family-name substitution, case folding, punctuation removal, inferred alias or automatic package equivalence. The identity digest covers all three exact fields.

Review input requires an actual JSON `true` human source-review acknowledgement. Numeric `1`, string `"true"`, missing acknowledgement and false are rejected. Source text, provider output and successful extraction cannot supply this authority. Future model tools may read reviewed records; they must not expose the human review/withdrawal mutation paths.

The interpretation is `human_reviewed_source_claims`, not independent testing, manufacturer certification or an automatic board safety verdict. A reviewer must inspect the retained PDF, exact ordering/package identity, stated revision, values, units and conditions. Exact quote binding establishes where text came from; it cannot establish that a table was interpreted correctly or that a claim is applicable to a circuit. Visual table/scanned-page review is explicitly distinct from parsed-text evidence.

Each record has server-bound project/part/reviewer identities, timestamp, sequence, previous revision ID and previous canonical SHA-256. First records have no parent. Withdrawals require a prior review and a reason, carry no active claim body and cannot be the first revision. PostgreSQL enforces immutable identity, append-only revisions/provenance, current-head lineage, record metadata/body binding and native UTF-8 byte-count/SHA-256 checks. Deferred constraints reject incomplete part/source publication. Retrieval receipts remain `unparsed` inside reviewed provenance.

## Attributes and quantities

Attributes use explicit keys, labels, citations and condition status. Missing fields record an explicit reason (`not_specified`, `not_reviewed`, `ambiguous`, `unreadable`, `not_applicable`) and note. Missing entries apply to whole keys; lookup/search must separately report requested rating/bound/condition scopes absent from a supplied key. A key cannot simultaneously be supplied and marked wholly missing.

Numeric source values are bounded decimal strings, preserving source decimal spelling. Floats, booleans, scientific notation, nonfinite numbers, thousands separators and inferred units are rejected. A numeric attribute retains a separate rating kind and bound:

| Rating kind | Allowed bounds |
| --- | --- |
| Guaranteed | Minimum, maximum, exact |
| Absolute maximum | Minimum, maximum |
| Recommended operating | Minimum, maximum, nominal |
| Typical | Typical |
| Nominal | Nominal |
| Informational | Exact |

Typical values never become guaranteed limits. Absolute-maximum values never become recommended operating points. Informational text is a separate attribute type and cannot silently enter numeric filtering. Duplicate key/rating/bound/condition scopes, contradictory minimum/maximum scopes and inconsistent dimensions for a key are rejected.

`spec_units.py` defines the closed `catalog_units/1` unit registry. Prefix conversion uses exact Decimal arithmetic with a private context, independent of global precision/exponent settings. Source values/units remain intact; derived canonical values are used for comparisons. Absolute temperature uses Kelvin with the Celsius offset; temperature differences and thermal resistance do not use that offset. Negative absolute Kelvin is invalid. A logarithmic dB ratio remains a distinct dimension from a linear ratio. Unrecognized units are rejected rather than guessed or assigned a dimension. Extending the registry requires explicit definitions, compatible versioning and conversion tests.

Numeric conditions specify a key, relation, value and unit. Text conditions remain literal. Condition status is explicit: complete/partial require supplied predicates; unspecified/not-applicable require none. Equivalent unit spellings and predicate order share a canonical condition digest. Duplicate predicates, inconsistent types/dimensions and contradictory numeric/text conditions fail validation. The binder does not infer omitted predicates, solve free-text conditions or assert logical equivalence of different interval descriptions. Search/comparison must preserve partial/unspecified status and reject unsupported applicability assumptions.

## Source binding

Each source pins an owned completed document and parse, exact PDF SHA-256, declared document revision and revision evidence. Bound provenance retains the original receipt (source/policy/fetcher identity, URLs, fetch time and PDF identity), parser identity, parsing time, canonical parse-result hash and actual document page count. The SQL resolver checks current project/submitting ownership, completed states, source/document/parse identity and known retained-object availability. No source or owner IDs are accepted as authority from an external client.

Parsed-text evidence pins a one-based PDF page, section label, full normalized page-text SHA-256, zero-based Unicode codepoint offset and exact quote. Quotes preserve whitespace, source Unicode and line breaks. The binder checks page existence, hash, range and exact substring. A visual citation pins the exact PDF/page and a section label; its method stays `pdf_visual_review`. It never invents OCR text or a parsed quote.

All quote windows for a source are read in one bounded parameterized SQL query using a requested-window relation and `substr`, without materializing whole pages/PDFs. Duplicate proofs are validated once. Text windows cannot be read before that resolver instance has checked the owned source. Publication locks user, project, part and owned document/parse parents through fresh binding and atomic persistence. Source foreign keys preserve referenced document/parse records; project/owner deletion removes the aggregate. Standalone read-only binding does not itself publish a record.

Limits: eight sources, 64 attributes, 64 missing fields, 16 predicates per attribute, eight citations per claim, four revision citations per source, 256 total citations and 64 KiB of quoted UTF-8 text. A quote is at most 2,000 codepoints. Input content is at most 128 KiB of JSON; bound content with captured provenance is at most 256 KiB. Limits reject oversized data explicitly.

## Verification

`test_spec_contracts.py` exercises exact unit conversion under hostile global Decimal settings, dimension/temperature distinctions, lexical/identity controls, rating-kind boundaries, condition/range contradictions, duplicate and missing scopes, citation limits, Unicode offsets, visual page bounds, altered proofs, batch SQL shape, revision lineage and actual published-schema round trips. These are declared controls rather than manufacturer evidence.

For a real retained PDF, use an explicitly created `parse_qa_*` account/source from `verify_parse_jobs.py`, then run from `server`:

```powershell
.venv/Scripts/python.exe tools/verify_spec_binding.py --parse-id OWNED_QA_PARSE_UUID --case tools/fixtures/spec_review.example.json
```

The example case is opt-in QA input for the [manufacturer PDF](https://www.ti.com/lit/ds/symlink/lm317.pdf), not an installed catalog or trusted-vendor seed. It supplies exact ordering/package and pin-count evidence with the main and addendum revision labels. Local case location names are expanded to exact source offsets/hashes; ambiguous or missing quotes fail. This read-only binder verifier checks actual SQL source binding, foreign user/project rejection and deliberate PDF/page/text-proof changes. It asserts every executed statement is a SELECT, creates no catalog record, changes no source bytes and runs no inference. It does not count as verification of the publication API or pending human review UI/catalog tools.

After rebuilding/deploying the API, the same read-only check can run against its actual packaged code from the repository root:

```powershell
docker compose exec -T api .venv/bin/python tools/verify_spec_binding.py --parse-id OWNED_QA_PARSE_UUID --case tools/fixtures/spec_review.example.json
```

## Durable publication and API

Migrations `20261107_0025` and `0026` add project-owned part identities, deferred canonical revision JSON, immutable provenance links, independent daily counters and stable creation-order history indexes. Apply migrations before deploying the updated API. PostgreSQL's native `pg_catalog.sha256(bytea)` is required and checked by the migration; no optional extension or weaker checksum is substituted.

Part identity cannot be renamed or merged by an amendment. Every successful review/withdrawal appends a revision and advances a derived head in the same transaction. PostgreSQL triggers enforce head/version/previous-hash binding and immutable identity, revision and provenance rows. They derive version, review count, retained bytes, withdrawal reservation and update time from inserted revisions. A deferred check requires every new part to have a complete first review and every reviewed revision to have exactly its declared owned source links. Direct revision/provenance/part deletion is rejected while the owning aggregate exists. Deferred source/head/lineage foreign keys allow complete project/owner cascades while preserving historical source references during normal use.

All routes authenticate the current project owner and submitting owner. Board routes derive the project server-side; the same project library is available through its owned boards. Catalog identity does not by itself bind a part to any canonical board component or revision.

| Method and path under `/assistant` | Behavior |
| --- | --- |
| `POST /boards/{board}/catalog/reviews` | `CreateSpecReview`; returns HTTP 201 with persisted revision metadata and current part metadata. |
| `GET /boards/{board}/catalog/review-options` | Owned form metadata: actual `ReviewContent` JSON Schema, supported units, exact decimal syntax and conversion metadata. |
| `POST /boards/{board}/catalog/reviews/check` | Read-only draft preflight; bounded semantic/source issues or advisory successful binding and content digest. |
| `POST /boards/{board}/catalog/lookup` | Owned exact identity selection and scope-explicit pinned field reads; catalog read rate limit. |
| `GET /boards/{board}/catalog` | Bounded part metadata, immutable creation-order `before` cursor, optional `state`, advertised operational limits. |
| `GET /catalog/parts/{part}` | Current part/head metadata. A withdrawn head is explicit. |
| `POST /catalog/parts/{part}/withdraw` | `WithdrawSpecReview`; appends a withdrawal with an explicit reason. |
| `GET /catalog/parts/{part}/revisions` | Bounded metadata history, newest version first, with an owned `before` cursor. |
| `GET /catalog/parts/{part}/revisions/{revision}` | Pinned revision metadata, current head and `is_current`. |
| `GET /catalog/parts/{part}/revisions/{revision}/artifact` | Exact canonical `component_spec/1` JSON attachment, byte count and SHA-256 ETag, no-store/nosniff. |

New identities require explicit `expected_revision_id: null`. Amendments/restorations/withdrawals require the exact current head UUID. A stale head conflicts with HTTP 409; immutable historical revisions remain inspectable without becoming current claims. Withdrawal records contain no active review body. Restoring claims requires another source-bound review, never a mutation of the old record.

One owner/client-request UUID namespace spans review and withdrawal commands. Identical input retries reuse their original revision before admission checks, even when the head has advanced or a quota is now full. Different action/project/part/input with the same UUID conflicts. A reused historical response reports the original revision and current head separately. Clients must retain an unconfirmed request UUID and exact input until delivery is resolved.

Defaults: 100 accepted reviews per user/day, 200 per project/day; 10,000 parts per user, 5,000 per project; 1,000 reviewed revisions per part; 256 MiB user/128 MiB project retained-plus-reserved logical JSON; 288 KiB per full canonical record; 120 reads/20 writes per minute per user. Configure `ASSISTANT_CATALOG_*` using `server/.env.example`. These quotas are independent of inference, PDF archive and extracted-text quotas. Logical JSON admission does not estimate PostgreSQL TOAST/index/WAL overhead; provision database capacity separately.

Each active reviewed part reserves a fixed 24 KiB for one future withdrawal, in addition to all retained revision bytes. Amendments reuse that reservation; restoration after withdrawal must acquire it again. Withdrawals bypass daily review, reviewed-revision and storage admission caps, consume only reserved bytes and release the unused reservation. Their bytes remain in history. They still require current ownership/head binding and the shared write rate limit. Worst-case supported Unicode identity/reason/version fields fit that reservation; a record cap lowered below the withdrawal size cannot prevent retraction. Counters and derived head/reservation changes roll back with failed publication. Daily admission counters survive project deletion and are never reset by withdrawal.

Metadata reads never materialize full canonical records. Artifact reads recheck the saved byte count, SHA-256, strict record contract and metadata/identity binding before returning bytes. The closed browser gateway exposes only the exact supported paths/methods, retains the 128 KiB request limit and streams canonical JSON bytes with a UUID-only filename and the saved ETag. Shared Redis rate-limit outages fail closed through the existing dependency-outage boundary.

For actual new QA accounts, real retrieval/archive/parsing, publication and browser gateway checks, run from `server`:

```powershell
.venv/Scripts/python.exe tools/verify_catalog.py --source-id texas_instruments --url https://www.ti.com/lit/ds/symlink/lm317.pdf --case tools/fixtures/spec_review.example.json --alternate-mpn LM317KCS.A --browser
```

This verifier supplies an explicit limited identity/pin-count QA review, tests concurrent duplicate requests and stale competing amendments, checks historical canonical bytes/hashes, rejects foreign scope and altered source proofs, exercises user-wide reservations across projects and daily-cap-safe maximum-length Unicode withdrawal, and verifies SQL tamper/hash/size/lineage/incomplete-publication rejection plus commit rollback. An explicitly supplied alternate orderable MPN must match the actual source ordering-row proof; no attribute values/conditions are inherited for it. It exercises part pagination while amending an older identity, then deletes only its newly created second QA project and checks aggregate cleanup/counter preservation. Browser checks use actual cookie-authenticated requests, canonical artifacts, explicit withdrawal, origin/body/method/path guards and the existing source-document UI. This is gateway coverage. No inference runs and no engineering safety verdict is generated.

## Authoring preflight

The owned `review-options` endpoint derives its units and validation schema directly from the running server contract. Unit scales and offsets are exact decimal strings; absolute temperatures and temperature differences remain separate dimensions. The rating/bound choices also come from the same immutable server mapping used by the semantic validator. This supplies form choices without independent browser-maintained unit or rating rules.

`component_spec_check_request.schema.json` accepts an explicit expected head and a draft `content` object. Incomplete/invalid fields produce at most twenty issues, with bounded paths/messages and an explicit truncation flag. Input values and exception contexts are omitted. Full `ReviewContent` validation remains authoritative, including the actual boolean human-review acknowledgement; preflight never fills or upgrades that acknowledgement. Foreign/missing boards still return 404 before content inspection. Missing or foreign source records produce the same fixed source issue within the authorized board scope.

`component_spec_check_result.schema.json` describes the `component_spec_check/1` response. Success means strict content validation, exact current-head comparison and actual owned source/page/quote binding passed at the time of the read. It returns the SHA-256 of `stable_digest(content.model_dump(mode="json"))`, bound-review JSON byte count and current owned identity/head metadata. A mismatch reports the current owned head and leaves the requested base unchanged. Invalid results have no successful content digest or byte count.

Preflight runs SELECT statements without row locks. It never creates catalog parts/revisions/source links, admits a daily review, reserves storage or changes the head. Every response explicitly states `publication: "not_created"` and `admission_checked: false`. It is not an approval token, capacity reservation, complete-record size guarantee or engineering verdict. Publication still revalidates content and exact expected head with its existing transactional locks, then checks current record/capacity/daily limits. Preflight and form metadata share the catalog read rate limit and retain the 128 KiB browser/API request limit. Draft objects are not exposed to model tools. The editor consumes this preflight through the authoring flow below.

## Editor catalog inspection and withdrawal

Open **Assistant → Catalog** to inspect the current project's exact part identities. State filters and bounded part/history pages retain explicit navigation. Selecting a review pins its immutable revision; background current-head refreshes never silently substitute a different claim body. Historical records identify their status and provide an explicit action to inspect the current record.

The reader checks the exact canonical byte count, SHA-256, UTF-8 JSON, supported render structure and metadata/identity binding before displaying or downloading a review. Claims show their rating kind, bound, condition scope, missing-field notes and citations. Parsed citations fetch a bounded window from the pinned extraction and check page/window hashes and the exact quote. Visual citations remain explicitly visual. Original PDF downloads check the owned project/document metadata and actual PDF digest against the pinned receipt. Retained receipt status remains `unparsed`.

Withdrawal requires an explicit reason and the exact current head. Human notes preserve paragraphs while rejecting hidden controls and non-NFC text. A new submission saves its UUID and exact normalized input before sending. Failed or lost delivery leaves that intent available across dialog close/reopen; checking it retries the same request. A definitive stale-head conflict clears that intent and refreshes current state. Confirmed withdrawal selects the returned immutable revision, focuses the notice and retains history. Unconfirmed intents survive dialog close, but are not persisted across a full page reload.

For real form, history, source and recovery verification, replace `--browser` above with `--browser-library`. This creates enough actual HTTP amendments for multi-page history, respects the unchanged write limiter and its `Retry-After`, and runs desktop/mobile accessibility, corrupted-delivery rejection, exact JSON/PDF downloads, cited text, pinned historical reads, external-amendment conflict, lost-response retry and reload checks. Only newly created QA accounts/projects are modified. Field-filtered lookup, search/comparison and model tools remain open A07 work.

## Editor review authoring

**Author new part review** opens a lazy-loaded form. Manufacturer/MPN/package are explicit; case and punctuation are preserved. Amendments lock that identity. Bounded source-document/extraction pages expose owned completed records; selecting a source binds its document, extraction and actual PDF digest. The retained PDF download verifies those bytes. Each source needs a revision label and its own revision evidence, and every declared source must support identity or a claim.

Capture parsed evidence by choosing the source, page and bounded character window. The form verifies extraction/window identity and hashes, then locates an exact quote without trimming or Unicode normalization. Page offsets count Unicode codepoints. Multiple matching occurrences require an explicit choice bound to that source/extraction/page/window; only the first hundred matches in a window are offered, with guidance to choose a more distinct quote or advance the window. Visual page evidence is a separate method with a fresh retained-page inspection acknowledgement. Neither method automatically selects itself as identity/revision/claim evidence.

Captured locations can be assigned to exact identity, a document revision and individual claims. Removing a source or location clears all its assignments and invalidates the overall acknowledgement. Forms support quantity/text claims, server-provided units and rating/bound choices, explicit complete/partial/unspecified/not-applicable condition scopes, quantity/text conditions, missing-field reasons and paragraph notes. All contract limits remain enforced by the server. Only one claim editor expands at a time, so the full supported claim list does not mount every condition/citation control simultaneously.

A source-review acknowledgement starts unchecked and resets after content or base changes. Preflight issues identify their field/group and can reveal/focus the relevant claim or condition. A successful check permits explicit publication of that exact draft; edits invalidate the check. Starting another check clears the previous success, including if its response is lost. Publication generates one UUID and freezes a detached full request before sending. An unknown response locks editing/discard and offers a retry of that identical request across dialog close/reopen. A definitive conflict or rejected input unlocks correction. An initial 429 also unlocks the draft because this first attempt was rejected; a 429 while retrying previously unknown delivery keeps that original intent. These in-memory drafts/intents do not survive a full page reload; the form states that limitation. Published immutable records do survive reload.

A stale head preserves the draft. The user can inspect the conflicting current record, acknowledge that inspection, explicitly choose that head as the new base and review/check again. There is no automatic rebase or merge. Restoration begins from an explicitly selected historical reviewed body while the current head is withdrawn; the new draft binds the withdrawn head and requires fresh human acknowledgement. A confirmed publication feeds its server-returned head directly into the inspector; a delayed older read cannot downgrade it. Confirmed results focus the notice without a later artifact load stealing focus.

For the actual authoring flow, replace `--browser` in the verifier command with `--browser-authoring`. After the native lifecycle checks, it creates a fresh project with two independently retrieved/archived/extracted copies of the supplied publisher PDF. These identical hashes exercise multi-source binding, not independent corroboration. The browser fills every published field through the form, checks actual PDF downloads, captures exact text, exercises a declared unpublished visual control and an invalid numeric condition, then checks field navigation, fresh acknowledgement, mobile accessibility/overflow, lost publication delivery, identical retry, conflict inspection/explicit base choice, delayed real part-read delivery, amendment, withdrawal, restoration and reload. Only the explicit limited QA source claims are published; no inference or design certification is involved.

Use `--browser-authoring-only` for a fresh real source/archive/parser/form regression after separately running the native catalog matrix; its report explicitly states that the native matrix was not repeated. Both modes create new QA accounts and actual retained sources. Neither mode lowers production limits or substitutes model/source results.

## Exact specification lookup

`component_spec_lookup_request.schema.json` and `component_spec_lookup_result.schema.json` describe the owned `POST /assistant/boards/{board}/catalog/lookup` contract. It is a read, shares the catalog read limiter and creates no review, daily admission or reservation. The existing `(project_id, mpn)` index narrows candidates. Ordinary indexed string predicates are paired with explicit `C` collation guards so case/accent folding in a deployment's default collation cannot change exact identity semantics. The board derives the project; even another project owned by the same user is outside this lookup scope.

An `mpn` selector requires an exact MPN and optionally exact manufacturer/package. Zero matches are `not_found`. Multiple identities, including withdrawn ones, are `ambiguous`; bounded candidate metadata contains no claim body. Candidate pages use immutable creation-order UUID pivots, resolve the pivot against the same owned exact query and never select the only row on a later ambiguous page. If a count/row race observes a second identity, selection stays ambiguous. A `part` selector explicitly chooses one owned project identity and can pin a `revision_id` for historical reads.

Default reads select the observed current head. An optional `expected_head_revision_id` fences stale selections. A head change detected between selection and private record loading returns `head_changed` without values. Explicit historical reads remain `pinned_revision` and report current head/state and `is_current` separately. `read_started_at` records when the lookup began; these metadata fields are observations, not a guarantee that a head cannot advance after the read. Artifact integrity, strict record validation and ownership are rechecked through the existing canonical record reader.

Up to sixteen field filters select an explicit key and optional rating, bound, full condition scope and target unit. Empty filters return all reviewed attributes and declared missing fields. Conditions use the same validation and canonical equivalence as source claims: relation, dimension, value, status and exact text all matter. Equivalent `1 V`/`1000 mV` quantity conditions match, while absolute/difference temperatures, different scope statuses and package labels remain distinct. Omitted condition filters mean all reviewed scopes, not unconditional applicability. Duplicate equivalent filters, contradictory condition scopes and incompatible rating/bound requests are rejected. Transport and normalized model query budgets are 128 KiB; results are capped at 512 KiB with an explicit request-for-fewer-scopes error rather than partial hidden output.

The response contains each selected source attribute once, retaining its original immutable review-array index. Per-filter `attribute_indices` refer to that table. Field statuses distinguish `matched`, `declared_missing`, `scope_not_reviewed`, `not_reviewed` and `withdrawn`; declared missing notes live in a separate deduplicated table. A supplied key does not make every rating, bound or operating-condition scope reviewed. A withdrawn head returns no active attributes or source claim body and never falls back to earlier values. Historical values require an explicit pinned revision.

Numeric attributes retain their exact source decimal/unit/rating/bound/conditions and add a canonical quantity. Requested conversions are separate values tied to attribute indices. Conversion uses a private 96-digit Decimal context and the versioned unit registry, including absolute-temperature offsets versus temperature differences. Incompatible dimensions and informational text return explicit conversion reasons with no invented numeric result. Conversion does not turn an informational feature statement into a guaranteed, recommended or absolute-maximum limit.

**Assistant ? Catalog ? Find catalog specifications** exposes exact identity selection, field/rating/bound/condition/unit filters, explicit missing-scope results, original and derived values, source citations/provenance and navigation to the hash-checked pinned review. Query changes hide the previous result; failed/lost reads clear it. Candidate choices are head-fenced. A changed head requires an explicit new read. Results show their read time and immutable revision; they do not silently refresh into different claims.

Run the full real source/catalog/API/browser check from `server`:

```powershell
.venv/Scripts/python.exe tools/verify_catalog.py --source-id texas_instruments --url https://www.ti.com/lit/ds/symlink/lm317.pdf --case tools/fixtures/spec_lookup_review.example.json --alternate-mpn LM317KCS.A --browser-lookup
```

The opt-in case adds the actual PDF's feature-text output-range lower endpoint as **informational**, with unspecified conditions. Its conversion is a source-backed arithmetic check, not a guaranteed operating limit. A second explicitly supplied publisher package-code label exercises exact-label ambiguity without inventing a second physical product or inferring package equivalence; it inherits no attribute values. Native checks cover owned scope, read-only SQL/counters, candidate paging across amendment, exact/case-sensitive matching, qualification/missing distinctions, conversions, head fencing and explicit historical reads after withdrawal. The browser checks actual forms, origin/method/body guards, ambiguous and empty-value identities, source/derived values, mobile accessibility/overflow, lost delivery, pinned review navigation, withdrawal and reload. Search, comparison and model-tool integration remain separate open A07 work.
