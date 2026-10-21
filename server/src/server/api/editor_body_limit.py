"""Bound editor JSON before FastAPI materializes or validates the request body."""

from collections.abc import Awaitable, Callable
from typing import Any
import re

from starlette.responses import JSONResponse


# Versioned with the browser-facing editor request contract.
MAX_COMMIT_BODY_BYTES = 8 * 1024 * 1024
MAX_PREVIEW_BODY_BYTES = 32 * 1024 * 1024
MAX_ASSISTANT_BODY_BYTES = 128 * 1024
MAX_SCENARIO_BODY_BYTES = 8 * 1024 * 1024
SCENARIO_PATH = re.compile(r"^/assistant/boards/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/scenarios/?$")


def _editor_limit(path: str, method: str, commit_limit: int, preview_limit: int) -> int | None:
    if method != "POST":
        return None
    if path == "/assistant" or path.startswith("/assistant/"):
        return MAX_SCENARIO_BODY_BYTES if SCENARIO_PATH.fullmatch(path) else MAX_ASSISTANT_BODY_BYTES
    parts = path.rstrip("/").split("/")
    if len(parts) != 4 or parts[0] != "" or parts[1] != "boards" or not parts[2]:
        return None
    return {"commits": commit_limit, "preview": preview_limit}.get(parts[3])


class EditorBodyLimitMiddleware:
    """Buffer at most the route limit and replay the original ASGI body messages."""

    def __init__(self, app: Callable[..., Awaitable[None]], *, commit_limit: int = MAX_COMMIT_BODY_BYTES, preview_limit: int = MAX_PREVIEW_BODY_BYTES) -> None:
        self.app = app
        self.commit_limit = commit_limit
        self.preview_limit = preview_limit

    async def __call__(self, scope: dict[str, Any], receive: Callable[..., Awaitable[dict[str, Any]]], send: Callable[..., Awaitable[None]]) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = _editor_limit(scope.get("path", ""), scope.get("method", ""), self.commit_limit, self.preview_limit)
        if limit is None:
            await self.app(scope, receive, send)
            return

        async def too_large() -> None:
            await JSONResponse({"detail": "Request body is too large"}, status_code=413)(scope, receive, send)

        for key, value in scope.get("headers", ()):
            if key == b"content-length":
                try:
                    if int(value) > limit:
                        await too_large()
                        return
                except ValueError:
                    pass  # The actual streamed byte count remains authoritative.
                break

        messages: list[dict[str, Any]] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > limit:
                    await too_large()
                    return
            messages.append(message)
            if message["type"] == "http.request" and not message.get("more_body", False):
                break

        index = 0

        async def replay_receive() -> dict[str, Any]:
            nonlocal index
            if index < len(messages):
                message = messages[index]
                index += 1
                return message
            return await receive()

        await self.app(scope, replay_receive, send)
