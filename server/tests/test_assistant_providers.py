import json
import unittest

import httpx

from server.assistant.providers import CompatibleAdapter, GeminiAdapter, OpenAIAdapter, ProviderConfig, ProviderError, resolve_config


class ProviderConfigurationTests(unittest.TestCase):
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


class ProviderTransportTests(unittest.IsolatedAsyncioTestCase):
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
