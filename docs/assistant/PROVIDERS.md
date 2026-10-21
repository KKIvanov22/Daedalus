# Assistant providers and worker

Provider credentials live in ignored `server/.env`. Keep API and worker configuration identical. Nothing is sent to a provider until a turn is submitted in a session with explicit provider consent.

## Gemini

```dotenv
ASSISTANT_PROVIDER=gemini
GEMINI_API_KEY=your-key
GEMINI_MODEL_STANDARD=gemini-2.5-flash
```

Gemini 2.5 Flash passed a live tool-calling test and a complete saved-board turn in this environment. Gemini 3.8 Flash appeared in the account's model list but returned HTTP 503 during verification. Model access and service availability must be checked with the actual account.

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

Configure per-turn call, step, token, byte and wall-time limits in `.env.example`. Daily token reservations apply independently to users and projects. Unused reservations are released after known usage is settled. If a provider request may have consumed tokens but no usage could be recovered, the reservation is conservatively charged and marked `billing_uncertain`; this is a quota accounting estimate, not a provider invoice or dollar-cost claim.

## Adding a native provider

Implement `ModelAdapter.complete` in `server/assistant/providers.py` (or a dedicated adapter module) and call `register_provider` with its factory, key environment variable and endpoint. Return normalized `ModelTurn`/`ToolCall` values and actual usage. Preserve provider-native context required for multi-step function calling. The adapter translates messages; it has no database or CAD authority. Add transport-contract tests and run the capability/turn scripts with the target account.

The orchestrator owns the allowed tools, revision scope, budgets, evidence/reference validation and final response validation. It accepts a final response only through a typed `finish_answer` tool call. Adapters retain provider-native reasoning/signature data only in the current in-memory execution context; it is not exposed in chat history or logged.

Gemini's serving grammar rejected the expanded analysis declarations with `too many states` when numeric/length matchers were compiled across the analysis union. Its adapter preserves closed object shapes, required fields, types and enums while moving numeric, length and format constraints into field descriptions. Every returned call still passes the original strict Pydantic validation before execution; HTTP and domain limits are unchanged. Provider grammar acceptance is not an authorization or validation boundary. The real capability check accepted the projected declarations; the full turn check exercises their actual use.

Implementation references: [Gemini function calling](https://ai.google.dev/gemini-api/docs/function-calling), [Gemini GenerateContent schema](https://ai.google.dev/api/generate-content), [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling), and [OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs).
