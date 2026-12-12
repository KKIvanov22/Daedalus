"""Provider adapters translate transport only; tool authority stays in the orchestrator.

Supported adapters are registered factories. Add another provider by implementing
ModelAdapter and registering a factory; no CAD, protocol or UI change is needed.
"""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import asyncio
import json
import hashlib
import math
import os
import random
import re
from typing import Callable, Protocol
from urllib.parse import quote, urlparse
import uuid

import httpx


class ProviderError(RuntimeError):
    def __init__(self, code: str, *, usage: dict | None = None, attempts: int = 1, billing_uncertain: bool | None = None):
        super().__init__(code)
        self.code = code
        self.usage = usage
        self.attempts = attempts
        self.billing_uncertain = usage is None if billing_uncertain is None else billing_uncertain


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
    provider_attempts: int = 1
    billing_uncertain: bool = False


@dataclass(frozen=True)
class HttpResult:
    data: dict
    attempts: int
    billing_uncertain: bool


@dataclass(frozen=True)
class ProviderConfig:
    provider: str
    api_key: str
    model: str
    base_url: str
    timeout_seconds: float = 60
    max_retries: int = 2
    retry_base_seconds: float = 0.5
    retry_max_seconds: float = 5.0


class ModelAdapter(Protocol):
    async def complete(self, *, instructions: str, conversation: list[dict], tools: list[dict], max_output_tokens: int) -> ModelTurn: ...


def _usage(value) -> dict:
    if not isinstance(value, dict):
        raise ProviderError("provider_missing_usage")
    return value


def _count(value, key) -> int:
    amount = value.get(key, 0)
    if type(amount) is not int or amount < 0:
        raise ProviderError("provider_invalid_usage")
    return amount


def _details(value, key) -> dict:
    details = value.get(key) or {}
    if not isinstance(details, dict):
        raise ProviderError("provider_invalid_usage")
    return details


def _gemini_usage(value) -> dict:
    usage = _usage(value)
    reasoning = _count(usage, "thoughtsTokenCount")
    normalized = {
        "input_tokens": _count(usage, "promptTokenCount"),
        "output_tokens": _count(usage, "candidatesTokenCount") + reasoning,
        "reasoning_tokens": reasoning,
        "cached_input_tokens": _count(usage, "cachedContentTokenCount"),
        "total_tokens": _count(usage, "totalTokenCount"),
    }
    if normalized["total_tokens"] <= 0:
        raise ProviderError("provider_invalid_usage")
    return normalized


def _openai_usage(value) -> dict:
    usage = _usage(value)
    return {
        "input_tokens": _count(usage, "input_tokens"),
        "output_tokens": _count(usage, "output_tokens"),
        "total_tokens": _count(usage, "total_tokens"),
        "reasoning_tokens": _count(_details(usage, "output_tokens_details"), "reasoning_tokens"),
        "cached_input_tokens": _count(_details(usage, "input_tokens_details"), "cached_tokens"),
    }


def _compatible_usage(value) -> dict:
    usage = _usage(value)
    return {
        "input_tokens": _count(usage, "prompt_tokens"),
        "output_tokens": _count(usage, "completion_tokens"),
        "reasoning_tokens": _count(_details(usage, "completion_tokens_details"), "reasoning_tokens"),
        "cached_input_tokens": _count(_details(usage, "prompt_tokens_details"), "cached_tokens"),
        "total_tokens": _count(usage, "total_tokens"),
    }


def _response_error(error: ProviderError, result: HttpResult) -> ProviderError:
    """Keep retry and billing uncertainty attached to errors after an HTTP 2xx."""
    return ProviderError(error.code, usage=error.usage, attempts=result.attempts,
                         billing_uncertain=error.billing_uncertain or result.billing_uncertain or error.usage is None)


class HttpAdapter:
    RETRYABLE_STATUSES = frozenset({500, 502, 503, 504})

    def __init__(self, config: ProviderConfig, *, transport=None, sleep=None, jitter=None):
        self.config = config
        self.transport = transport
        self.sleep = sleep or asyncio.sleep
        self.jitter = jitter or random.uniform

    async def count_text_tokens(self,text: str) -> int:
        """Optional evaluation capability; never estimates another tokenizer."""
        raise ProviderError("provider_token_count_unsupported")

    @staticmethod
    def _retry_after_seconds(value):
        if not value:
            return None
        try:
            seconds = float(value)
            return seconds if math.isfinite(seconds) and seconds >= 0 else None
        except ValueError:
            try:
                when = parsedate_to_datetime(value)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return None

    async def post(self, path, body, headers):
        retries = 0
        retry_delay = None
        attempts = 0
        try:
            async with httpx.AsyncClient(timeout=self.config.timeout_seconds, transport=self.transport, follow_redirects=False) as client:
                while True:
                    attempts += 1
                    async with client.stream("POST", self.config.base_url.rstrip("/") + path, json=body, headers=headers) as response:
                        if response.status_code >= 300:
                            status = response.status_code
                            retry_after = self._retry_after_seconds(response.headers.get("Retry-After"))
                            if status in self.RETRYABLE_STATUSES and retries < self.config.max_retries:
                                backoff_limit = min(self.config.retry_max_seconds, self.config.retry_base_seconds * (2 ** retries))
                                if retry_after is not None and retry_after > self.config.retry_max_seconds:
                                    raise ProviderError(f"provider_http_{status}", attempts=attempts, billing_uncertain=status >= 500)
                                retry_delay = retry_after if retry_after is not None else self.jitter(0.0, backoff_limit)
                                retries += 1
                            else:
                                raise ProviderError(f"provider_http_{status}", attempts=attempts, billing_uncertain=status >= 500)
                        else:
                            chunks, size = [], 0
                            async for chunk in response.aiter_bytes():
                                size += len(chunk)
                                if size > 8 * 1024 * 1024:
                                    raise ProviderError("provider_response_too_large", attempts=attempts, billing_uncertain=True)
                                chunks.append(chunk)
                            try:
                                data = json.loads(b"".join(chunks))
                            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                                raise ProviderError("provider_invalid_json", attempts=attempts, billing_uncertain=True) from error
                            if not isinstance(data, dict):
                                raise ProviderError("provider_invalid_response", attempts=attempts, billing_uncertain=True)
                            return HttpResult(data, attempts, retries > 0)
                    await self.sleep(retry_delay)
        except httpx.RequestError as error:
            raise ProviderError("provider_unavailable", attempts=attempts, billing_uncertain=True) from error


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
        result = await self.post("/responses", {"model": self.config.model, "instructions": instructions, "input": inputs, "tools": [{"type": "function", "strict": True, **tool} for tool in tools], "tool_choice": "required", "max_output_tokens": max_output_tokens, "store": False, "include": ["reasoning.encrypted_content"]}, {"Authorization": f"Bearer {self.config.api_key}"})
        data = result.data
        try:
            usage = _openai_usage(data.get("usage"))
        except ProviderError as error:
            if data.get("status") in (None, "completed"):
                raise _response_error(error, result) from error
            usage = None
        if data.get("status") not in (None, "completed"):
            raise ProviderError("provider_incomplete", usage=usage, attempts=result.attempts, billing_uncertain=result.billing_uncertain or usage is None)
        try:
            native = data["output"]
            calls = tuple(ToolCall(item["call_id"], item["name"], json.loads(item["arguments"])) for item in native if item["type"] == "function_call")
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise ProviderError("provider_invalid_tool_call", usage=usage, attempts=result.attempts, billing_uncertain=result.billing_uncertain) from error
        return ModelTurn(calls, {"role": "assistant", "native": native}, usage, result.attempts, result.billing_uncertain)


def gemini_schema(schema):
    """Project validation bounds into guidance for Gemini's finite grammar.

    Large numeric/array matchers across unions can exceed Gemini's serving
    state budget. Types, closed objects, enums and required fields remain in
    the grammar. The original Pydantic schema still validates every tool call
    before execution; these hints never grant authority or relax validation.
    """
    if isinstance(schema, list):
        return [gemini_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    hints = {key: value for key, value in schema.items() if key in {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems", "minLength", "maxLength", "format"}}
    result = {}
    for key, value in schema.items():
        if key in hints:
            continue
        if key in {"properties", "$defs", "definitions", "patternProperties", "dependentSchemas"}:
            # Property names are data, even when named "format" or "maximum".
            result[key] = {name: gemini_schema(child) for name, child in value.items()}
        elif key in {"enum", "const", "examples", "default"}:
            result[key] = deepcopy(value)
        else:
            result[key] = gemini_schema(value)
    if hints:
        result["description"] = (result.get("description", "")+" Server validation: "+json.dumps(hints, separators=(",", ":"))).strip()
    return result


class GeminiAdapter(HttpAdapter):
    async def count_text_tokens(self,text: str) -> int:
        if not isinstance(text,str) or len(text.encode("utf-8"))>64*1024*1024:
            raise ProviderError("provider_token_count_input_limit")
        result=await self.post(f"/models/{quote(self.config.model,safe='')}:countTokens",
            {"contents":[{"role":"user","parts":[{"text":text}]}]}, {"x-goog-api-key":self.config.api_key,"Api-Revision":"2026-05-20"})
        data=result.data
        value=data.get("totalTokens")
        if type(value) is not int or value<0 or text and value==0:raise ProviderError("provider_invalid_token_count")
        return value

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
        result = await self.post(f"/models/{quote(self.config.model, safe='')}:generateContent", {"systemInstruction": {"parts": [{"text": instructions}]}, "contents": contents, "tools": [{"functionDeclarations": [{"name": tool["name"], "description": tool["description"], "parametersJsonSchema": gemini_schema(tool["parameters"])} for tool in tools]}], "toolConfig": {"functionCallingConfig": {"mode": "ANY"}}, "generationConfig": {"maxOutputTokens": max_output_tokens}}, {"x-goog-api-key": self.config.api_key})
        data = result.data
        try:usage = _gemini_usage(data.get("usageMetadata"))
        except ProviderError:usage = None
        try:
            candidate = data["candidates"][0]
            if candidate.get("finishReason") not in (None, "STOP"):
                raise ProviderError("provider_incomplete", usage=usage, attempts=result.attempts, billing_uncertain=result.billing_uncertain or usage is None)
            native = candidate["content"]
            calls = []
            for part in native["parts"]:
                if "functionCall" in part:
                    call = part["functionCall"]
                    calls.append(ToolCall(call.get("id") or "local_" + uuid.uuid4().hex, call["name"], call.get("args", {}), call.get("id")))
        except (KeyError, IndexError, TypeError) as error:
            raise ProviderError("provider_invalid_tool_call", usage=usage, attempts=result.attempts, billing_uncertain=result.billing_uncertain or usage is None) from error
        if usage is None:
            try:usage = _gemini_usage(data.get("usageMetadata"))
            except ProviderError as error:raise _response_error(error, result) from error
        return ModelTurn(tuple(calls), {"role": "assistant", "native": native}, usage, result.attempts, result.billing_uncertain)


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
        result = await self.post("/chat/completions", {"model": self.config.model, "messages": messages, "tools": [{"type": "function", "function": {**tool, "strict": True}} for tool in tools], "tool_choice": "required", "max_tokens": max_output_tokens}, {"Authorization": f"Bearer {self.config.api_key}"})
        data = result.data
        try:
            usage = _compatible_usage(data.get("usage"))
        except ProviderError as error:
            choices = data.get("choices")
            complete_choice = (isinstance(choices, list) and bool(choices) and isinstance(choices[0], dict)
                               and choices[0].get("finish_reason") in ("tool_calls", "stop"))
            if complete_choice:
                raise _response_error(error, result) from error
            usage = None
        try:
            choice = data["choices"][0]
            if choice.get("finish_reason") not in (None, "tool_calls", "stop"):
                raise ProviderError("provider_incomplete", usage=usage, attempts=result.attempts, billing_uncertain=result.billing_uncertain or usage is None)
            native = choice["message"]
            calls = tuple(ToolCall(item["id"], item["function"]["name"], json.loads(item["function"]["arguments"])) for item in native.get("tool_calls", []))
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
            raise ProviderError("provider_invalid_tool_call", usage=usage, attempts=result.attempts, billing_uncertain=result.billing_uncertain or usage is None) from error
        if usage is None:
            try:usage = _compatible_usage(data.get("usage"))
            except ProviderError as error:raise _response_error(error, result) from error
        return ModelTurn(calls, {"role": "assistant", "native": native}, usage, result.attempts, result.billing_uncertain)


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
    try:
        max_retries = int(env.get("ASSISTANT_PROVIDER_MAX_RETRIES", "2"))
        retry_base_seconds = float(env.get("ASSISTANT_PROVIDER_RETRY_BASE_SECONDS", "0.5"))
        retry_max_seconds = float(env.get("ASSISTANT_PROVIDER_RETRY_MAX_SECONDS", "5"))
    except ValueError as error:
        raise ProviderError("provider_retry_config_invalid") from error
    if (not 0 <= max_retries <= 5 or not math.isfinite(retry_base_seconds) or not math.isfinite(retry_max_seconds)
        or not 0 < retry_base_seconds <= retry_max_seconds <= 60):
        raise ProviderError("provider_retry_config_invalid")
    return ProviderConfig(name, key, model, base_url, max_retries=max_retries,
                          retry_base_seconds=retry_base_seconds, retry_max_seconds=retry_max_seconds)


def adapter_for(config: ProviderConfig) -> ModelAdapter:
    return PROVIDERS[config.provider].factory(config)


def provider_binding(config: ProviderConfig) -> str:
    """Bind consent to its actual data recipient, independently of model tier."""
    return hashlib.sha256(f"{config.provider}:{config.base_url.rstrip('/')}".encode()).hexdigest()
