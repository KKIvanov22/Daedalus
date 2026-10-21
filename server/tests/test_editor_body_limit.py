import unittest

from server.api.editor_body_limit import EditorBodyLimitMiddleware


class EditorBodyLimitTests(unittest.IsolatedAsyncioTestCase):
    async def invoke(self, *, path: str, chunks: list[bytes], headers: list[tuple[bytes, bytes]] | None = None, method: str = "POST") -> tuple[list[dict], list[bytes], int]:
        received = [{"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1} for index, chunk in enumerate(chunks)]
        if not received:
            received = [{"type": "http.request", "body": b"", "more_body": False}]
        output: list[dict] = []
        app_body: list[bytes] = []
        reads = 0

        async def receive() -> dict:
            nonlocal reads
            reads += 1
            return received.pop(0) if received else {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            output.append(message)

        async def app(_scope: dict, read, write) -> None:
            while True:
                message = await read()
                app_body.append(message.get("body", b""))
                if not message.get("more_body", False):
                    break
            await write({"type": "http.response.start", "status": 200, "headers": []})
            await write({"type": "http.response.body", "body": b"ok"})

        middleware = EditorBodyLimitMiddleware(app, commit_limit=5, preview_limit=7)
        await middleware({"type": "http", "path": path, "method": method, "headers": headers or []}, receive, send)
        return output, app_body, reads

    async def test_declared_oversize_is_rejected_before_reading(self) -> None:
        output, app_body, reads = await self.invoke(path="/boards/board-id/commits", chunks=[b"123456"], headers=[(b"content-length", b"6")])
        self.assertEqual(output[0]["status"], 413)
        self.assertEqual(app_body, [])
        self.assertEqual(reads, 0)

    async def test_chunked_oversize_is_rejected_before_the_app(self) -> None:
        output, app_body, reads = await self.invoke(path="/boards/board-id/commits", chunks=[b"123", b"456"])
        self.assertEqual(output[0]["status"], 413)
        self.assertEqual(app_body, [])
        self.assertEqual(reads, 2)

    async def test_understated_content_length_does_not_bypass_stream_limit(self) -> None:
        output, app_body, _ = await self.invoke(path="/boards/board-id/commits", chunks=[b"123456"], headers=[(b"content-length", b"1")])
        self.assertEqual(output[0]["status"], 413)
        self.assertEqual(app_body, [])

    async def test_in_limit_chunks_are_replayed_unchanged(self) -> None:
        output, app_body, reads = await self.invoke(path="/boards/board-id/commits", chunks=[b"12", b"345"])
        self.assertEqual(output[0]["status"], 200)
        self.assertEqual(app_body, [b"12", b"345"])
        self.assertEqual(reads, 2)

    async def test_preview_uses_its_own_limit(self) -> None:
        accepted, app_body, _ = await self.invoke(path="/boards/board-id/preview", chunks=[b"1234567"])
        rejected, _, _ = await self.invoke(path="/boards/board-id/preview", chunks=[b"12345678"])
        self.assertEqual(accepted[0]["status"], 200)
        self.assertEqual(app_body, [b"1234567"])
        self.assertEqual(rejected[0]["status"], 413)

    async def test_unrelated_routes_are_not_subject_to_editor_limit(self) -> None:
        output, app_body, _ = await self.invoke(path="/projects", chunks=[b"12345678"])
        self.assertEqual(output[0]["status"], 200)
        self.assertEqual(app_body, [b"12345678"])

    async def test_assistant_stream_is_bounded_before_parsing(self) -> None:
        output, app_body, _ = await self.invoke(path="/assistant/boards/b/tools", chunks=[b"x" * (128 * 1024), b"x"])
        self.assertEqual(output[0]["status"], 413)
        self.assertEqual(app_body, [])

    async def test_only_exact_scenario_route_has_a_larger_transport_budget(self):
        base = "/assistant/boards/12345678-1234-1234-1234-123456789012/"
        large = b"x"*(128*1024+1)
        accepted, body, _ = await self.invoke(path=base+"scenarios", chunks=[large])
        self.assertEqual(accepted[0]["status"], 200)
        self.assertEqual(body, [large])
        for suffix in ("tools", "context", "analyses", "scenarios/other", "scenarios//"):
            rejected, _, _ = await self.invoke(path=base+suffix, chunks=[large])
            self.assertEqual(rejected[0]["status"], 413)
        rejected, _, reads = await self.invoke(path=base+"scenarios", chunks=[], headers=[(b"content-length", str(8*1024*1024+1).encode())])
        self.assertEqual(rejected[0]["status"], 413)
        self.assertEqual(reads, 0)
