# Reviewed source claims

The strict `component_spec/1` record and review-command contracts, exact unit conversions and owned SQL source binder are implemented. Durable append-only catalog persistence, human review API/UI, field-filtered lookup, bounded search/comparison and assistant tools remain A07 work. These contracts alone do not create catalog authority or complete the specification workflow.

`component_spec.schema.json` describes a complete revision. `component_spec_review.schema.json` describes new-review input. Regenerate both from `server` with `.venv/Scripts/python.exe tools/export_spec_schemas.py`. Published JSON Schema covers structure, enumerations and sizes; server validators additionally enforce cross-field semantics, Unicode normalization, budgets, consistent bounds and database-backed source ownership/citation checks. A JSON Schema pass alone does not establish a valid review.

## Identity and authority

Manufacturer, exact MPN and package are explicit nonempty NFC strings. Case, punctuation and package designators remain significant. There is no family-name substitution, case folding, punctuation removal, inferred alias or automatic package equivalence. The identity digest covers all three exact fields.

Review input requires an actual JSON `true` human source-review acknowledgement. Numeric `1`, string `"true"`, missing acknowledgement and false are rejected. Source text, provider output and successful extraction cannot supply this authority. Future model tools may read reviewed records; they must not expose the human review/withdrawal mutation paths.

The interpretation is `human_reviewed_source_claims`, not independent testing, manufacturer certification or an automatic board safety verdict. A reviewer must inspect the retained PDF, exact ordering/package identity, stated revision, values, units and conditions. Exact quote binding establishes where text came from; it cannot establish that a table was interpreted correctly or that a claim is applicable to a circuit. Visual table/scanned-page review is explicitly distinct from parsed-text evidence.

Each record has server-bound project/part/reviewer identities, timestamp, sequence, previous revision ID and previous canonical SHA-256. First records have no parent. Withdrawals require a prior review and a reason, carry no active claim body and cannot be the first revision. Persistence must enforce these lineage bindings atomically; the contract does not replace that pending database work. Retrieval receipts remain `unparsed` inside reviewed provenance.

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

All quote windows for a source are read in one bounded parameterized SQL query using a requested-window relation and `substr`, without materializing whole pages/PDFs. Duplicate proofs are validated once. Text windows cannot be read before that resolver instance has checked the owned source. A future publish transaction must hold the project/source parents through binding and atomic persistence; read-only binding does not itself prevent a later ownership/deletion race.

Limits: eight sources, 64 attributes, 64 missing fields, 16 predicates per attribute, eight citations per claim, four revision citations per source, 256 total citations and 64 KiB of quoted UTF-8 text. A quote is at most 2,000 codepoints. Input content is at most 128 KiB of JSON; bound content with captured provenance is at most 256 KiB. Limits reject oversized data explicitly.

## Verification

`test_spec_contracts.py` exercises exact unit conversion under hostile global Decimal settings, dimension/temperature distinctions, lexical/identity controls, rating-kind boundaries, condition/range contradictions, duplicate and missing scopes, citation limits, Unicode offsets, visual page bounds, altered proofs, batch SQL shape, revision lineage and actual published-schema round trips. These are declared controls rather than manufacturer evidence.

For a real retained PDF, use an explicitly created `parse_qa_*` account/source from `verify_parse_jobs.py`, then run from `server`:

```powershell
.venv/Scripts/python.exe tools/verify_spec_binding.py --parse-id OWNED_QA_PARSE_UUID --case tools/fixtures/spec_review.example.json
```

The example case is opt-in QA input for the [manufacturer PDF](https://www.ti.com/lit/ds/symlink/lm317.pdf), not an installed catalog or trusted-vendor seed. It supplies exact ordering/package and pin-count evidence with the main and addendum revision labels. Local case location names are expanded to exact source offsets/hashes; ambiguous or missing quotes fail. The verifier checks actual SQL source binding, foreign user/project rejection and deliberate PDF/page/text-proof changes. It asserts every executed statement is a SELECT, creates no catalog record, changes no source bytes and runs no inference. It does not count as verification of the pending review API/UI or catalog tools.

After rebuilding/deploying the API, the same read-only check can run against its actual packaged code from the repository root:

```powershell
docker compose exec -T api .venv/bin/python tools/verify_spec_binding.py --parse-id OWNED_QA_PARSE_UUID --case tools/fixtures/spec_review.example.json
```
