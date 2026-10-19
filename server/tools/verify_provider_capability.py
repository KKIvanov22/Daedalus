"""Verify the configured provider's tool-calling transport without board data."""
import asyncio
import json

from server.core import config as _config  # Load the local environment.
from server.assistant.providers import ProviderError, adapter_for, resolve_config


async def main():
    config = resolve_config()
    adapter = adapter_for(config)
    response = await adapter.complete(instructions="Verify the API connection. Call verify_connection with status ready.", conversation=[{"role": "user", "content": "Verify function calling."}], tools=[{"name": "verify_connection", "description": "Verify function calling support.", "parameters": {"type": "object", "properties": {"status": {"type": "string", "enum": ["ready"]}}, "required": ["status"], "additionalProperties": False}}], max_output_tokens=2048)
    assert len(response.calls) == 1
    assert response.calls[0].name == "verify_connection"
    assert response.calls[0].arguments == {"status": "ready"}
    print(json.dumps({"status": "passed", "provider": config.provider, "model": config.model, "usage": response.usage}))


if __name__ == "__main__":
    asyncio.run(main())
