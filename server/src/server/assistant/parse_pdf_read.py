"""Cancellable retained-PDF read with storage credentials isolated from parsing."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .document_fetch import stop
from .document_sources import DocumentError
from .parse_pdf_read_child import PdfReadRequest


async def read_saved_pdf(snapshot, *, seconds, check):
    request = PdfReadRequest(key=snapshot["key"], size=snapshot["size"], sha256=snapshot["sha256"])
    if snapshot["body"] is not None:
        body = snapshot["body"]
        if len(body) != request.size or hashlib.sha256(body).hexdigest() != request.sha256 or not body.startswith(b"%PDF-"):
            raise DocumentError("parse_pdf_integrity_failed")
        await check()
        return body
    process = communication = None
    try:
        async with asyncio.timeout(seconds):
            await check()
            with TemporaryDirectory(prefix="daedalus-parse-read-") as directory:
                environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"}
                for name in ("S3_BUCKET", "S3_REGION", "S3_ENDPOINT_URL", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_ADDRESSING_STYLE"):
                    value = os.environ.get("ASSISTANT_PARSE_"+name) or os.environ.get(name)
                    if value:
                        environment[name] = value
                try:
                    process = await asyncio.create_subprocess_exec(sys.executable, "-I", "-B", "-m", "server.assistant.parse_pdf_read_child", cwd=directory, env=environment, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
                    communication = asyncio.create_task(process.communicate(request.model_dump_json().encode()))
                    while not communication.done():
                        await check()
                        await asyncio.wait({communication}, timeout=.1)
                    await communication
                    await check()
                    error = Path(directory)/"error.json"
                    if error.is_file() and error.stat().st_size <= 256:
                        code = json.loads(error.read_bytes()).get("code")
                        if code in {"parse_pdf_missing", "parse_pdf_integrity_failed", "parse_pdf_storage_unavailable", "parse_invalid_read_request"}:
                            raise DocumentError(code)
                    output = Path(directory)/"document.pdf"
                    if process.returncode or not output.is_file() or output.stat().st_size != request.size:
                        raise DocumentError("parse_pdf_storage_unavailable")
                    body = output.read_bytes()
                    if hashlib.sha256(body).hexdigest() != request.sha256 or not body.startswith(b"%PDF-"):
                        raise DocumentError("parse_pdf_integrity_failed")
                    return body
                finally:
                    if process is not None:
                        await stop(process)
                    if communication is not None:
                        await communication
    except TimeoutError as error:
        raise DocumentError("parse_pdf_read_deadline") from error
    except (OSError, ValueError, TypeError) as error:
        raise DocumentError("parse_pdf_storage_unavailable") from error
