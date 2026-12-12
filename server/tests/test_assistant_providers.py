import json
import unittest

import httpx

from server.assistant.providers import CompatibleAdapter, GeminiAdapter, OpenAIAdapter, ProviderConfig, ProviderError, gemini_schema, resolve_config


class ProviderConfigurationTests(unittest.TestCase):
    def test_gemini_projection_preserves_schema_keyword_property_names_and_enum_data(self):
        schema = {"type": "object", "properties": {"format": {"type": "string", "maxLength": 8}, "maximum": {"type": "number", "maximum": 4}}, "enum": [{"maximum": 4, "format": "data"}]}
        projected = gemini_schema(schema)
        self.assertEqual(set(projected["properties"]), {"format", "maximum"})
        self.assertEqual(projected["properties"]["format"]["type"], "string")
        self.assertEqual(projected["properties"]["maximum"]["type"], "number")
        self.assertEqual(projected["enum"], schema["enum"])

    def test_gemini_grammar_projection_keeps_structure_and_server_validation(self):
        from server.assistant.orchestrator import TOOL_MODELS, declarations
        from pydantic import ValidationError
        original = next(tool["parameters"] for tool in declarations() if tool["name"] == "get_waveform_window")
        before = json.dumps(original, sort_keys=True)
        projected = gemini_schema(original)
        self.assertEqual(json.dumps(original, sort_keys=True), before)
        self.assertFalse(projected["additionalProperties"])
        self.assertEqual(projected["required"], original["required"])
        self.assertEqual(projected["properties"]["representation"], original["properties"]["representation"])
        points = projected["properties"]["max_points"]
        self.assertEqual(points["type"], "integer")
        self.assertNotIn("maximum", points)
        self.assertIn('"maximum":500', points["description"])
        with self.assertRaises(ValidationError):
            TOOL_MODELS["get_waveform_window"][0](job_id="12345678-1234-1234-1234-123456789012", signal_id="s", start=0, stop=1, max_points=501)

    def test_raw_environment_key_whitespace_is_normalized_without_accepting_injection(self):
        env = {"GEMINI_API_KEY": " test-key \r\n", "GEMINI_MODEL_STANDARD": "test-model"}
        self.assertEqual(resolve_config(env=env).api_key, "test-key")
        with self.assertRaises(ProviderError) as error:
            resolve_config(env={**env, "GEMINI_API_KEY": "key\r\nInjected: header"})
        self.assertEqual(error.exception.code, "provider_key_invalid")
    def test_provider_auto_detects_unambiguous_key_without_hardcoded_model(self):
        config = resolve_config(env={"GEMINI_API_KEY": "test-key", "GEMINI_MODEL_STANDARD": "test-model"})
        self.assertEqual((config.provider, config.model), ("gemini", "test-model"))
        with self.assertRaises(ProviderError):
            resolve_config(env={"GEMINI_API_KEY": "test-key"})

    def test_multiple_provider_keys_require_explicit_selection(self):
        env = {"GEMINI_API_KEY": "g", "OPENAI_API_KEY": "o", "ASSISTANT_MODEL_STANDARD": "model"}
        with self.assertRaises(ProviderError) as error:
            resolve_config(env=env)
        self.assertEqual(error.exception.code, "provider_selection_required")
        self.assertEqual(resolve_config(env={**env, "ASSISTANT_PROVIDER": "openai"}).provider, "openai")

    def test_compatible_endpoint_and_model_are_configurable(self):
        env = {"ASSISTANT_API_KEY": "secret", "ASSISTANT_MODEL_STANDARD": "model", "ASSISTANT_BASE_URL": "https://example.com/v1"}
        self.assertEqual(resolve_config(env=env).provider, "compatible")
        for endpoint in ("http://169.254.169.254", "https://key@example.com/v1", "https://example.com/?key=secret", "file:///tmp"):
            with self.assertRaises(ProviderError):
                resolve_config(env={**env, "ASSISTANT_BASE_URL": endpoint})

    def test_provider_retry_policy_is_bounded_and_configurable(self):
        env = {"GEMINI_API_KEY": "key", "GEMINI_MODEL_STANDARD": "model"}
        config = resolve_config(env=env)
        self.assertEqual((config.max_retries, config.retry_base_seconds, config.retry_max_seconds), (2, 0.5, 5.0))
        configured = resolve_config(env={**env, "ASSISTANT_PROVIDER_MAX_RETRIES": "1", "ASSISTANT_PROVIDER_RETRY_BASE_SECONDS": "0.25", "ASSISTANT_PROVIDER_RETRY_MAX_SECONDS": "2"})
        self.assertEqual((configured.max_retries, configured.retry_base_seconds, configured.retry_max_seconds), (1, 0.25, 2.0))
        for invalid in ({"ASSISTANT_PROVIDER_MAX_RETRIES": "6"}, {"ASSISTANT_PROVIDER_RETRY_BASE_SECONDS": "nan"}, {"ASSISTANT_PROVIDER_RETRY_BASE_SECONDS": "2", "ASSISTANT_PROVIDER_RETRY_MAX_SECONDS": "1"}):
            with self.subTest(invalid=invalid), self.assertRaises(ProviderError) as error:
                resolve_config(env={**env, **invalid})
            self.assertEqual(error.exception.code, "provider_retry_config_invalid")


class ProviderTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_token_counter_uses_configured_model_and_exact_unicode_content_without_inference(self):
        def handler(request):
            self.assertEqual(request.url.path,"/v1beta/models/configured-model:countTokens")
            self.assertEqual(request.headers["x-goog-api-key"],"test-key")
            self.assertEqual(request.headers["api-revision"],"2026-05-20")
            self.assertNotIn("test-key",str(request.url))
            self.assertEqual(json.loads(request.content),{"contents":[{"role":"user","parts":[{"text":"Ω · 0 · exact 30000001 nm"}]}]})
            return httpx.Response(200,json={"totalTokens":17})
        adapter=GeminiAdapter(ProviderConfig("gemini","test-key","configured-model","https://example.com/v1beta"),transport=httpx.MockTransport(handler))
        self.assertEqual(await adapter.count_text_tokens("Ω · 0 · exact 30000001 nm"),17)

    async def test_unavailable_and_malformed_counts_never_fall_back_to_byte_estimates(self):
        config=ProviderConfig("gemini","test-key","configured-model","https://example.com/v1beta",max_retries=0)
        for body in [{},{"totalTokens":True},{"totalTokens":-1},{"totalTokens":1.5},{"totalTokens":0}]:
            with self.subTest(body=body):
                adapter=GeminiAdapter(config,transport=httpx.MockTransport(lambda request:httpx.Response(200,json=body)))
                with self.assertRaises(ProviderError) as error:await adapter.count_text_tokens("nonempty")
                self.assertEqual(error.exception.code,"provider_invalid_token_count")
        adapter=GeminiAdapter(config,transport=httpx.MockTransport(lambda request:httpx.Response(503,json={"error":"private provider body"})))
        with self.assertRaises(ProviderError) as error:await adapter.count_text_tokens("content")
        self.assertEqual(error.exception.code,"provider_http_503")
        self.assertNotIn("private",str(error.exception))

    async def test_unsupported_provider_count_is_explicit_and_does_not_send_a_request(self):
        def forbidden(request):raise AssertionError("An unsupported tokenizer must not invoke generation")
        adapter=OpenAIAdapter(ProviderConfig("openai","test-key","configured-model","https://example.com/v1"),transport=httpx.MockTransport(forbidden))
        with self.assertRaises(ProviderError) as error:await adapter.count_text_tokens("content")
        self.assertEqual(error.exception.code,"provider_token_count_unsupported")

    async def test_gemini_preserves_thought_signatures_and_function_call_ids(self):
        requests = []
        native = {"role": "model", "parts": [{"thoughtSignature": "opaque-signature", "functionCall": {"id": "fc1", "name": "get_board_overview", "args": {}}}]}

        def handler(request):
            requests.append(json.loads(request.content))
            self.assertEqual(request.headers["x-goog-api-key"], "test-key")
            self.assertNotIn("test-key", str(request.url))
            return httpx.Response(200, json={"candidates": [{"content": native, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "thoughtsTokenCount": 7, "totalTokenCount": 22}})

        adapter = GeminiAdapter(ProviderConfig("gemini", "test-key", "configured-model", "https://example.com/v1beta"), transport=httpx.MockTransport(handler))
        turn = await adapter.complete(instructions="policy", conversation=[{"role": "user", "content": "question"}], tools=[], max_output_tokens=100)
        self.assertEqual(turn.calls[0].provider_call_id, "fc1")
        await adapter.complete(instructions="policy", conversation=[{"role": "user", "content": "question"}, turn.message, {"role": "tool", "name": "get_board_overview", "call_id": "fc1", "provider_call_id": "fc1", "result": {"components": 3}}], tools=[], max_output_tokens=100)
        self.assertEqual(requests[1]["contents"][1], native)
        self.assertEqual(requests[1]["contents"][2]["parts"][0]["functionResponse"]["id"], "fc1")
        self.assertEqual(turn.usage["total_tokens"], 22)
        self.assertEqual(turn.usage["output_tokens"], 12)
        self.assertEqual(turn.usage["reasoning_tokens"], 7)

    async def test_gemini_retries_transient_overload_and_marks_billing_uncertain(self):
        attempts, delays = [], []
        native = {"role": "model", "parts": [{"functionCall": {"id": "fc1", "name": "get_board_overview", "args": {}}}]}

        def handler(request):
            attempts.append(request)
            if len(attempts) == 1:
                return httpx.Response(503, headers={"Retry-After": "2"}, json={"error": "overloaded"})
            return httpx.Response(200, json={"candidates": [{"content": native, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "thoughtsTokenCount": 0, "totalTokenCount": 15}})

        async def sleep(delay):
            delays.append(delay)

        config = ProviderConfig("gemini", "test-key", "configured-model", "https://example.com/v1beta", max_retries=2, retry_base_seconds=0.5, retry_max_seconds=5)
        adapter = GeminiAdapter(config, transport=httpx.MockTransport(handler), sleep=sleep, jitter=lambda low, high: high)
        turn = await adapter.complete(instructions="policy", conversation=[{"role": "user", "content": "question"}], tools=[], max_output_tokens=100)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(delays, [2.0])
        self.assertEqual(turn.provider_attempts, 2)
        self.assertTrue(turn.billing_uncertain)
        self.assertEqual(turn.calls[0].name, "get_board_overview")

    async def test_retry_after_above_configured_bound_does_not_retry_early(self):
        attempts, delays = [], []

        def handler(request):
            attempts.append(request)
            return httpx.Response(503, headers={"Retry-After": "20"}, text="private provider body")

        async def sleep(delay):
            delays.append(delay)

        config = ProviderConfig("gemini", "secret", "model", "https://example.com", max_retries=2, retry_base_seconds=0.5, retry_max_seconds=5)
        adapter = GeminiAdapter(config, transport=httpx.MockTransport(handler), sleep=sleep)
        with self.assertRaises(ProviderError) as error:
            await adapter.complete(instructions="policy", conversation=[], tools=[], max_output_tokens=100)
        self.assertEqual(error.exception.code, "provider_http_503")
        self.assertEqual(error.exception.attempts, 1)
        self.assertTrue(error.exception.billing_uncertain)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(delays, [])
        self.assertNotIn("private", str(error.exception))

    async def test_gemini_incomplete_response_preserves_validated_usage(self):
        usage = {"promptTokenCount": 90, "candidatesTokenCount": 12, "thoughtsTokenCount": 7, "cachedContentTokenCount": 8, "totalTokenCount": 109}
        adapter = GeminiAdapter(ProviderConfig("gemini", "test-key", "configured-model", "https://example.com/v1beta"), transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "MAX_TOKENS"}], "usageMetadata": usage})))
        with self.assertRaises(ProviderError) as error:
            await adapter.complete(instructions="policy", conversation=[], tools=[], max_output_tokens=100)
        self.assertEqual(error.exception.code, "provider_incomplete")
        self.assertEqual(error.exception.usage, {"input_tokens": 90, "output_tokens": 19, "reasoning_tokens": 7, "cached_input_tokens": 8, "total_tokens": 109})

    async def test_openai_and_compatible_incomplete_responses_preserve_usage(self):
        openai_usage = {"input_tokens": 4, "output_tokens": 3, "total_tokens": 7}
        openai = OpenAIAdapter(ProviderConfig("openai", "test-key", "model", "https://example.com/v1"), transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"status": "incomplete", "usage": openai_usage, "output": []})))
        with self.assertRaises(ProviderError) as error:
            await openai.complete(instructions="policy", conversation=[], tools=[], max_output_tokens=10)
        self.assertEqual(error.exception.usage["total_tokens"], 7)

        compatible_usage = {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7}
        compatible = CompatibleAdapter(ProviderConfig("compatible", "test-key", "model", "https://example.com/v1"), transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {"role": "assistant"}}], "usage": compatible_usage})))
        with self.assertRaises(ProviderError) as error:
            await compatible.complete(instructions="policy", conversation=[], tools=[], max_output_tokens=10)
        self.assertEqual(error.exception.usage["total_tokens"], 7)

    async def test_openai_responses_keeps_reasoning_and_disables_storage(self):
        requests = []
        native = [{"type": "reasoning", "id": "r", "summary": [], "encrypted_content": "opaque"}, {"type": "function_call", "call_id": "c", "name": "get_board_overview", "arguments": "{}"}]

        def handler(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={"status": "completed", "output": native, "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}})

        adapter = OpenAIAdapter(ProviderConfig("openai", "test-key", "configured-model", "https://example.com/v1"), transport=httpx.MockTransport(handler))
        turn = await adapter.complete(instructions="policy", conversation=[{"role": "user", "content": "question"}], tools=[], max_output_tokens=100)
        await adapter.complete(instructions="policy", conversation=[turn.message, {"role": "tool", "call_id": "c", "result": {}}], tools=[], max_output_tokens=100)
        self.assertFalse(requests[0]["store"])
        self.assertEqual(requests[0]["include"], ["reasoning.encrypted_content"])
        self.assertEqual(requests[1]["input"][:2], native)
        self.assertEqual(requests[1]["input"][2]["type"], "function_call_output")

    async def test_compatible_adapter_normalizes_tool_calls_and_usage(self):
        def handler(request):
            self.assertTrue(str(request.url).endswith("/chat/completions"))
            return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "tool_calls": [{"id": "c", "type": "function", "function": {"name": "get_board_overview", "arguments": "{}"}}]}}], "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}})
        adapter = CompatibleAdapter(ProviderConfig("compatible", "test-key", "model", "https://example.com/v1"), transport=httpx.MockTransport(handler))
        turn = await adapter.complete(instructions="policy", conversation=[], tools=[], max_output_tokens=100)
        self.assertEqual(turn.calls[0].name, "get_board_overview")
        self.assertEqual(turn.usage["total_tokens"], 7)

    async def test_provider_failure_is_typed_and_does_not_echo_response_or_key(self):
        adapter = GeminiAdapter(ProviderConfig("gemini", "secret", "model", "https://example.com"), transport=httpx.MockTransport(lambda request: httpx.Response(401, text="secret")))
        with self.assertRaises(ProviderError) as error:
            await adapter.complete(instructions="policy", conversation=[], tools=[], max_output_tokens=100)
        self.assertEqual(str(error.exception), "provider_http_401")
        self.assertEqual(error.exception.attempts, 1)
        self.assertFalse(error.exception.billing_uncertain)
