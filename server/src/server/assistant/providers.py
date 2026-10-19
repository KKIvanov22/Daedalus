"""Provider adapters translate transport only; tool authority stays in the orchestrator.

Supported adapters are registered factories. Add another provider by implementing
ModelAdapter and registering a factory; no CAD, protocol or UI change is needed.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
from typing import Callable, Protocol
from urllib.parse import quote, urlparse
import uuid

import httpx


class ProviderError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict
    provider_call_id: str | None = None


@dataclass(frozen=True)
class ModelTurn:
    calls: tuple[ToolCall, ...]
    message: dict
    usage: dict


@dataclass(frozen=True)
class ProviderConfig:
    provider: str
    api_key: str
    model: str
    base_url: str
    timeout_seconds: float = 60


class ModelAdapter(Protocol):
    async def complete(self, *, instructions: str, conversation: list[dict], tools: list[dict], max_output_tokens: int) -> ModelTurn: ...


class HttpAdapter:
    def __init__(self, config: ProviderConfig, *, transport=None):
        self.config = config
        self.transport = transport

    async def post(self, path, body, headers):
        try:
            async with httpx.AsyncClient(timeout=self.config.timeout_seconds, transport=self.transport, follow_redirects=False) as client:
                async with client.stream("POST", self.config.base_url.rstrip("/") + path, json=body, headers=headers) as response:
                    if response.status_code >= 300:
                        raise ProviderError(f"provider_http_{response.status_code}")
                    chunks, size = [], 0
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > 8 * 1024 * 1024:
                            raise ProviderError("provider_response_too_large")
                        chunks.append(chunk)
                    data = json.loads(b"".join(chunks))
                    if not isinstance(data, dict):
                        raise ProviderError("provider_invalid_response")
                    return data
        except httpx.RequestError as error:
            raise ProviderError("provider_unavailable") from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ProviderError("provider_invalid_json") from error


class OpenAIAdapter(HttpAdapter):
    async def complete(self, *, instructions, conversation, tools, max_output_tokens):
        inputs = []
        for message in conversation:
            if message["role"] == "assistant":
                inputs.extend(message["native"])
            elif message["role"] == "tool":
                inputs.append({"type": "function_call_output", "call_id": message["call_id"], "output": json.dumps(message["result"], separators=(",", ":"))})
            else:
                inputs.append({"role": message["role"], "content": message["content"]})
        data = await self.post("/responses", {"model": self.config.model, "instructions": instructions, "input": inputs, "tools": [{"type": "function", "strict": True, **tool} for tool in tools], "tool_choice": "required", "max_output_tokens": max_output_tokens, "store": False}, {"Authorization": f"Bearer {self.config.api_key}"})
        if data.get("status") not in (None, "completed"):
            raise ProviderError("provider_incomplete")
        try:
            native = data["output"]
            calls = tuple(ToolCall(item["call_id"], item["name"], json.loads(item["arguments"])) for item in native if item["type"] == "function_call")
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise ProviderError("provider_invalid_tool_call") from error
        return ModelTurn(calls, {"role": "assistant", "native": native}, data.get("usage", {}))


class GeminiAdapter(HttpAdapter):
    async def complete(self, *, instructions, conversation, tools, max_output_tokens):
        contents = []
        for message in conversation:
            if message["role"] == "assistant":
                # Preserve the complete content, including thought signatures.
                contents.append(message["native"])
            elif message["role"] == "tool":
                response = {"name": message["name"], "response": message["result"]}
                if message.get("provider_call_id"):
                    response["id"] = message["provider_call_id"]
                part = {"functionResponse": response}
                if contents and contents[-1]["role"] == "user" and all("functionResponse" in item for item in contents[-1]["parts"]):
                    contents[-1]["parts"].append(part)
                else:
                    contents.append({"role": "user", "parts": [part]})
            else:
                contents.append({"role": "user", "parts": [{"text": message["content"]}]})
        data = await self.post(f"/models/{quote(self.config.model, safe='')}:generateContent", {"systemInstruction": {"parts": [{"text": instructions}]}, "contents": contents, "tools": [{"functionDeclarations": [{"name": tool["name"], "description": tool["description"], "parametersJsonSchema": tool["parameters"]} for tool in tools]}], "toolConfig": {"functionCallingConfig": {"mode": "ANY"}}, "generationConfig": {"maxOutputTokens": max_output_tokens}}, {"x-goog-api-key": self.config.api_key})
        try:
            candidate = data["candidates"][0]
            if candidate.get("finishReason") not in (None, "STOP"):
                raise ProviderError("provider_incomplete")
            native = candidate["content"]
            calls = []
            for part in native["parts"]:
                if "functionCall" in part:
                    call = part["functionCall"]
                    calls.append(ToolCall(call.get("id") or "local_" + uuid.uuid4().hex, call["name"], call.get("args", {}), call.get("id")))
        except (KeyError, IndexError, TypeError) as error:
            raise ProviderError("provider_invalid_tool_call") from error
        usage = data.get("usageMetadata", {})
        return ModelTurn(tuple(calls), {"role": "assistant", "native": native}, {"input_tokens": usage.get("promptTokenCount", 0), "output_tokens": usage.get("candidatesTokenCount", 0), "reasoning_tokens": usage.get("thoughtsTokenCount", 0), "total_tokens": usage.get("totalTokenCount", 0)})


class CompatibleAdapter(HttpAdapter):
    """OpenAI Chat Completions wire protocol for configured third-party services."""
    async def complete(self, *, instructions, conversation, tools, max_output_tokens):
        messages = [{"role": "system", "content": instructions}]
        for message in conversation:
            if message["role"] == "assistant":
                messages.append(message["native"])
            elif message["role"] == "tool":
                messages.append({"role": "tool", "tool_call_id": message["call_id"], "content": json.dumps(message["result"], separators=(",", ":"))})
            else:
                messages.append({"role": message["role"], "content": message["content"]})
        data = await self.post("/chat/completions", {"model": self.config.model, "messages": messages, "tools": [{"type": "function", "function": {**tool, "strict": True}} for tool in tools], "tool_choice": "required", "max_tokens": max_output_tokens}, {"Authorization": f"Bearer {self.config.api_key}"})
        try:
            choice = data["choices"][0]
            if choice.get("finish_reason") not in (None, "tool_calls", "stop"):
                raise ProviderError("provider_incomplete")
            native = choice["message"]
            calls = tuple(ToolCall(item["id"], item["function"]["name"], json.loads(item["function"]["arguments"])) for item in native.get("tool_calls", []))
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
            raise ProviderError("provider_invalid_tool_call") from error
        usage = data.get("usage", {})
        return ModelTurn(calls, {"role": "assistant", "native": native}, {"input_tokens": usage.get("prompt_tokens", 0), "output_tokens": usage.get("completion_tokens", 0), "total_tokens": usage.get("total_tokens", 0)})


@dataclass(frozen=True)
class ProviderRegistration:
    factory: Callable[[ProviderConfig], ModelAdapter]
    key_env: str
    base_url: str | None


PROVIDERS: dict[str, ProviderRegistration] = {}


def register_provider(name: str, factory: Callable[[ProviderConfig], ModelAdapter], *, key_env: str, base_url: str | None):
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in PROVIDERS:
        raise ValueError("Provider name must be unique and use lowercase identifiers")
    PROVIDERS[name] = ProviderRegistration(factory, key_env, base_url)


register_provider("gemini", GeminiAdapter, key_env="GEMINI_API_KEY", base_url="https://generativelanguage.googleapis.com/v1beta")
register_provider("openai", OpenAIAdapter, key_env="OPENAI_API_KEY", base_url="https://api.openai.com/v1")
register_provider("compatible", CompatibleAdapter, key_env="ASSISTANT_API_KEY", base_url=None)


def resolve_config(tier="standard", env=None) -> ProviderConfig:
    env = os.environ if env is None else env
    name = env.get("ASSISTANT_PROVIDER", "").strip()
    if not name:
        configured = [key for key, provider in PROVIDERS.items() if env.get(provider.key_env)]
        if len(configured) != 1:
            raise ProviderError("provider_selection_required" if configured else "provider_not_configured")
        name = configured[0]
    provider = PROVIDERS.get(name)
    if provider is None:
        raise ProviderError("provider_unknown")
    key = env.get(provider.key_env, "").strip()
    if not key:
        raise ProviderError("provider_key_missing")
    if any(character.isspace() or ord(character) < 32 for character in key):
        raise ProviderError("provider_key_invalid")
    prefix = name.upper()
    model = env.get(f"{prefix}_MODEL_{tier.upper()}") or env.get(f"ASSISTANT_MODEL_{tier.upper()}") or env.get(f"{prefix}_MODEL_STANDARD") or env.get("ASSISTANT_MODEL_STANDARD")
    if not model or not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,255}", model):
        raise ProviderError("provider_model_missing")
    base_url = env.get(f"{prefix}_BASE_URL") or env.get("ASSISTANT_BASE_URL") or provider.base_url
    parsed = urlparse(base_url or "")
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"})):
        raise ProviderError("provider_endpoint_invalid")
    return ProviderConfig(name, key, model, base_url)


def adapter_for(config: ProviderConfig) -> ModelAdapter:
    return PROVIDERS[config.provider].factory(config)
