"""Real Linux HTTPS/resource checks; no database, provider or application keys.

Run in an isolated server-image container with bounded /tmp and public egress.
The explicitly supplied source policy is never installed as an implicit default.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time
from unittest.mock import patch

from server.assistant.document_fetch import fetch_document
from server.assistant.document_sources import DocumentError, DocumentLimits, DocumentSource


async def verify(source, url):
    result = await fetch_document(source, url)
    assert result.body.startswith(b"%PDF-")
    assert result.receipt["sha256"] == hashlib.sha256(result.body).hexdigest()
    assert result.receipt["size_bytes"] == len(result.body)
    assert result.receipt["status"] == "unparsed"
    assert len(result.body) > 1024, "Choose a real datasheet larger than the byte-limit regression"
    try:
        await fetch_document(source, url, limits=DocumentLimits(document_bytes=1024))
    except DocumentError as error:
        assert error.code == "document_bytes_exceeded", error.code
    else:
        raise AssertionError("The real document exceeded the configured byte budget")

    original = asyncio.create_subprocess_exec
    observed = {}

    async def instrument(*args, **kwargs):
        process = await original(*args, **kwargs)
        observed["process"] = process
        return process

    class CancelledByOwner(Exception):
        pass

    async def cancel():
        if "process" in observed:
            process = observed["process"]
            environment = Path(f"/proc/{process.pid}/environ").read_bytes().split(b"\x00")
            forbidden = (b"GEMINI_API_KEY=", b"OPENAI_API_KEY=", b"JWT_SECRET_KEY=", b"DATABASE_URL=", b"AWS_SECRET_ACCESS_KEY=", b"HTTPS_PROXY=")
            assert not any(item.startswith(forbidden) for item in environment)
            raise CancelledByOwner

    with patch.dict(os.environ, {"GEMINI_API_KEY": "parent-only-qa-marker", "JWT_SECRET_KEY": "parent-only-qa-marker", "HTTPS_PROXY": "http://127.0.0.1:9"}), patch("asyncio.create_subprocess_exec", side_effect=instrument):
        try:
            await fetch_document(source, url, check=cancel)
        except CancelledByOwner:
            pass
        else:
            raise AssertionError("Owner cancellation was ignored")
    assert observed["process"].returncode is not None
    assert not Path(f"/proc/{observed['process'].pid}").exists()

    # Deliberate process fault injection: an actual child ignores SIGTERM and
    # stalls. No network/model response or document bytes are substituted.
    async def stalled(*args, **kwargs):
        process = await original(sys.executable, "-c", "import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)", **kwargs)
        observed["stalled"] = process
        return process

    started = time.monotonic()
    with patch("asyncio.create_subprocess_exec", side_effect=stalled):
        try:
            await fetch_document(source, url, limits=DocumentLimits(wall_seconds=1))
        except DocumentError as error:
            assert error.code == "document_wall_budget_exceeded", error.code
        else:
            raise AssertionError("A stalled child exceeded the wall budget")
    assert time.monotonic()-started < 4
    assert observed["stalled"].returncode == -signal.SIGKILL
    assert not Path(f"/proc/{observed['stalled'].pid}").exists()
    print(json.dumps({"verification": "passed", "receipt": result.receipt, "real_byte_budget": "passed", "owner_cancellation_and_secret_exclusion": "passed", "stalled_child_killed_and_reaped": "passed", "specifications_verified": False}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    if args.source.stat().st_size > 16384:
        raise SystemExit("Source policy exceeds the request budget")
    asyncio.run(verify(DocumentSource.model_validate_json(args.source.read_bytes()), args.url))


if __name__ == "__main__":
    main()
