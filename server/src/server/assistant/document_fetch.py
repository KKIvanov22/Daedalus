"""Bounded document retrieval in a credential-free Linux process group."""
import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory

from .document_sources import DocumentError, DocumentLimits, DocumentReceipt, DocumentSource, fetcher_digest, public_address


@dataclass(frozen=True)
class RetrievedDocument:
    body: bytes
    receipt: dict


async def stop(process):
    if process.returncode is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), 1)
    except TimeoutError:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.wait()


async def fetch_document(source: DocumentSource, url: str, *, limits=None, check=None):
    if sys.platform != "linux":
        raise DocumentError("document_requires_linux_worker")
    limits = limits or DocumentLimits()
    url = source.authorize(url)
    request = json.dumps({"source": source.model_dump(mode="json"), "url": url, "limits": limits.model_dump(mode="json")}, ensure_ascii=True).encode()
    if len(request) > 16384:
        raise DocumentError("document_request_exceeded")
    process = communication = None
    try:
        async with asyncio.timeout(limits.wall_seconds):
            if check:
                await check()
            with TemporaryDirectory(prefix="daedalus-document-") as directory:
                path = Path(directory)
                environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
                try:
                    process = await asyncio.create_subprocess_exec(sys.executable, "-I", "-B", "-m", "server.assistant.document_fetch_child", cwd=directory, env=environment, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
                    communication = asyncio.create_task(process.communicate(request))
                    while not communication.done():
                        if check:
                            await check()
                        await asyncio.wait({communication}, timeout=.1)
                    await communication
                    if check:
                        await check()
                    error_file = path/"error.json"
                    if error_file.is_file() and error_file.stat().st_size <= 256:
                        error = json.loads(error_file.read_bytes())
                        # A fixed protocol, never an exception/body/log from a
                        # remote server. Reject malformed child output below.
                        code = error.get("code")
                        if code in ERROR_CODES:
                            raise DocumentError(code)
                    if process.returncode:
                        raise DocumentError("document_resource_or_process_failure")
                    pdf, record = path/"document.pdf", path/"receipt.json"
                    if not pdf.is_file() or not 5 <= pdf.stat().st_size <= limits.document_bytes or not record.is_file() or record.stat().st_size > 16384:
                        raise DocumentError("document_invalid_output")
                    body = pdf.read_bytes()
                    receipt = DocumentReceipt.model_validate_json(record.read_bytes()).model_dump(mode="json", by_alias=True, exclude_none=True)
                    if not body.startswith(b"%PDF-") or receipt["source_id"] != source.source_id or receipt["source_policy_sha256"] != source.digest() or receipt["fetcher_sha256"] != fetcher_digest() or receipt["requested_url"] != url or receipt["sha256"] != hashlib.sha256(body).hexdigest() or receipt["size_bytes"] != len(body):
                        raise DocumentError("document_invalid_output")
                    source.authorize(receipt["final_url"])
                    public_address(receipt["peer_address"])
                    if not isinstance(receipt.get("redirects"), list) or len(receipt["redirects"]) > limits.redirects:
                        raise DocumentError("document_invalid_output")
                    for redirect in receipt["redirects"]:
                        source.authorize(redirect)
                    return RetrievedDocument(body=body, receipt=receipt)
                finally:
                    if process is not None:
                        await stop(process)
                    if communication is not None:
                        await communication
    except TimeoutError as error:
        raise DocumentError("document_wall_budget_exceeded") from error
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise DocumentError("document_invalid_output") from error


ERROR_CODES = frozenset({
    "document_source_not_allowed", "document_nonpublic_address", "document_dns_unavailable", "document_peer_mismatch", "document_https_unavailable", "document_headers_exceeded", "document_redirect_limit", "document_redirect_loop", "document_http_status", "document_content_type", "document_content_encoding", "document_invalid_framing", "document_bytes_exceeded", "document_incomplete", "document_pdf_header", "document_request_exceeded", "document_invalid_request", "document_fetch_failed",
})
