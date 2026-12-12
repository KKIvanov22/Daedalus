# Assistant providers and worker

Provider credentials live in ignored `server/.env`. Keep API and worker configuration identical. Nothing is sent to a provider until a turn is submitted in a session with explicit provider consent.

## Gemini

```dotenv
ASSISTANT_PROVIDER=gemini
GEMINI_API_KEY=your-key
GEMINI_MODEL_STANDARD=your-accessible-tool-capable-model
```

Model access and service availability must be checked with the actual account. On 2026-10-22 the replacement key could list Gemini 2.5 Flash, but inference returned HTTP 404 stating that it was unavailable to new users. The configured Gemini 3.8 Flash then passed the real tool-calling capability check after an initial HTTP 503. Listing a model is not proof that the account can generate with it. Model identifiers remain configuration, with no automatic substitution.

On 2026-12-11, two full turns using `gemini-3.8-flash` returned HTTP 503 even though a capability check passed. On 2026-12-12, the account's live model list confirmed `gemini-4-hydrogen` supports `generateContent`; the local `server/.env` was updated to that model and the API/assistant worker were recreated. A real function-call capability check passed (178 tokens), followed by a Docker-backed end-to-end board/constraint turn (17,420 total tokens) that returned persisted evidence for board overview and design constraints. A later real function-call request to Gemini 4 Hydrogen returned HTTP 429 even though the model remained listed. The ignored local `server/.env` was switched to `gemini-3.8-flash`; host and Docker worker function-call checks passed (162 and 158 tokens). After the catalog model turn timed out before its final answer, the live account model list was checked again and the ignored local setting changed to `gemini-3.5-flash-lite`. Host and Docker worker function-call checks passed at 88 tokens each. Earlier catalog calls then confirmed lookup/search/comparison tool use, though one failed answer validation and another exceeded the unchanged 40,000-token cap. A fresh source-backed optimizer turn on the same configured model subsequently completed in Docker at 24,300 tokens with its successful result cited; see `TICKETS.md`. Google continues to list `gemini-3.5-flash-lite` in its [Gemini model catalog](https://ai.google.dev/gemini-api/docs/models), and this real turn confirms the configured identifier works. The current local setting remains Gemini 3.5 Flash-Lite. Model listings and capability checks do not prove other workflows; run the task-specific acceptance gate after account/model changes.

## OpenAI

```dotenv
ASSISTANT_PROVIDER=openai
OPENAI_API_KEY=your-key
OPENAI_MODEL_STANDARD=your-accessible-tool-capable-model
```

The adapter uses Responses function calls with strict schemas and `store=false`. Live account verification is still required when switching to this provider.

## Other providers with the Chat Completions protocol

```dotenv
ASSISTANT_PROVIDER=compatible
ASSISTANT_API_KEY=your-key
ASSISTANT_BASE_URL=https://your-provider.example/v1
COMPATIBLE_MODEL_STANDARD=your-accessible-tool-capable-model
```

The endpoint must support required function calls, strict JSON Schema tool declarations, call IDs and usage reporting. HTTPS is required except for local loopback endpoints. Secrets are passed in headers. Arbitrary provider URLs cannot be supplied by a chat message or browser request.

Provider-specific `*_MODEL_FAST` and `*_MODEL_DEEP` override the standard model for those requested tiers. Common `ASSISTANT_MODEL_STANDARD`, `ASSISTANT_MODEL_FAST`, and `ASSISTANT_MODEL_DEEP` are alternatives. Omit `ASSISTANT_PROVIDER` to select the single provider whose key is configured; multiple keys require explicit selection. Switching an already-supported provider needs environment configuration and container recreation, without editor or tool changes.

Consent is bound to the provider and its configured endpoint, not just a generic boolean. A provider/endpoint change requires fresh consent in an existing conversation. Sessions created before this binding was introduced also require fresh consent. Revoking consent cancels pending/active generation and blocks future turns; it does not erase data already received by the provider. Its account and retention policies still apply.

## Deployment and verification

```powershell
docker compose up -d --build api assistant-worker
server/.venv/Scripts/python.exe server/tools/verify_provider_capability.py
server/.venv/Scripts/python.exe server/tools/verify_assistant_turn.py
```

Recreate API and worker after editing environment values. `GET /assistant/capabilities` reports configured provider/model readiness to authenticated clients; it does not make a paid test request. The capability script verifies real tool support with a synthetic prompt. The turn script creates isolated QA accounts/projects/boards and verifies persisted tool evidence. It leaves QA data available for inspection and never prints credentials.

Workers claim pending turns transactionally from PostgreSQL; Redis provides wake notifications. Lost wake notifications cannot lose jobs. Session/message locks and a partial unique index prevent simultaneous turns within one conversation. A lost worker lease produces an explicit failure; it does not blindly replay an inference request. Cancellation stops generation and rejects results from an outdated board revision.

Configure per-turn call, step, token, byte and wall-time limits in `.env.example`. Daily token reservations apply independently to users and projects. Unused reservations are released after known usage is settled. Adapters preserve validated usage returned with an incomplete response so the worker can settle the measured amount; if a provider request may have consumed tokens but no usage could be recovered, the reservation is conservatively charged and marked `billing_uncertain`. Quota accounting is not a provider invoice or dollar-cost claim.

## Transient inference-service failures

The adapters make a bounded number of retries for explicit transient HTTP 5xx responses, using exponential backoff with jitter and honoring `Retry-After` only when it fits the configured maximum delay. Authentication, model-not-found and rate-limit responses are not retried. Defaults are two retries, a 0.5-second base delay and a 5-second maximum; set `ASSISTANT_PROVIDER_MAX_RETRIES=0` to disable retries. These settings apply consistently to Gemini, OpenAI and compatible providers.

A provider may account for a request even when it returns an error. When a retry succeeds, the turn records `provider_attempts`, `provider_retries` and `provider_billing_uncertain`; the worker conservatively charges the full existing turn reservation. If retries are exhausted, the failed request is also settled conservatively. This does not raise the turn token budget or assert the provider's final invoice. Requests remain side-effect free until a validated tool call is returned, and the orchestrator's existing tool/evidence authorization still applies.

## Adding a native provider

Implement `ModelAdapter.complete` in `server/assistant/providers.py` (or a dedicated adapter module) and call `register_provider` with its factory, key environment variable and endpoint. Return normalized `ModelTurn`/`ToolCall` values and actual usage. Preserve provider-native context required for multi-step function calling. The adapter translates messages; it has no database or CAD authority. Add transport-contract tests and run the capability/turn scripts with the target account.

The orchestrator owns the allowed tools, revision scope, budgets, evidence/reference validation and final response validation. It accepts a final response only through a typed `finish_answer` tool call. Adapters retain provider-native reasoning/signature data only in the current in-memory execution context; it is not exposed in chat history or logged.

Each turn starts with navigation schemas. The typed `select_toolset` control switches to scenarios, simulation, geometry or checks for the next model step, replacing the previous schemas while retaining executed evidence and native conversation context. All tools remain discoverable through the selector description; there is no provider-specific or keyword-based routing. The selector must run alone and supplies no engineering evidence. It counts against the existing tool/step/token/time budgets and cannot reset the analysis submission limit. Unknown or currently undeclared calls fail closed. Usage records include the prompt version, switch count, active group and cumulative canonical tool-schema JSON bytes; these bytes are a transport diagnostic, not a token or billing estimate. The normal provider usage remains authoritative for token accounting.

Gemini's serving grammar rejected the expanded analysis declarations with `too many states` when numeric/length matchers were compiled across the analysis union. Its adapter preserves closed object shapes, required fields, types and enums while moving numeric, length and format constraints into field descriptions. Every returned call still passes the original strict Pydantic validation before execution; HTTP and domain limits are unchanged. Provider grammar acceptance is not an authorization or validation boundary. The real capability check accepted the projected declarations; the full turn check exercises their actual use.

Implementation references: [Gemini function calling](https://ai.google.dev/gemini-api/docs/function-calling), [Gemini GenerateContent schema](https://ai.google.dev/api/generate-content), [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling), and [OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

On 2026-12-12, prompt `dcp-engineering-v17` added a per-step JSON Schema enum for `finish_answer.evidence_ids`, limited to evidence IDs from successful tool results already executed in that turn; server-side validation and the 40,000-token budget are unchanged. The focused backend suite passed 25 tests. A real `gemini-3.5-flash-lite` source-backed lookup/search/comparison turn completed in Docker at 32,595 total tokens, and the production-browser workflow opened exact and historical source pins, rejected a mismatched pin, and discarded delayed evidence after navigation. The browser run exposed a same-session selection state bug in the client, which was fixed and verified after rebuilding the production client image. See `TICKETS.md` for the turn and browser evidence IDs.

A subsequent configured optimizer request on 2026-12-12 returned HTTP 503 before any tool call. The same configured Gemini 3.5 Flash-Lite function-calling probe passed on both the host and Docker assistant worker immediately afterward (88 tokens each). The probe confirms the credential/model endpoint was callable at probe time; it does not count as a successful optimizer workflow. The optimizer ticket remains open in `TICKETS.md`.

On 2026-12-12, a configured Gemini 3.5 Flash-Lite proposal workflow passed the single-draft case and production-browser navigation/explicit commit/undo on prompt v19. Mixed-draft attempts remain open: one v18 answer referenced an entity absent from the saved revision and was rejected; two v19 mixed runs returned HTTP 503 before draft creation. The actual mixed artifact from the v18 run contained the exact requested preview, but the assistant response did not pass validation. See `TICKETS.md`; no provider substitution or budget increase was used.
