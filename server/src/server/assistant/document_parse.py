"""Isolated, bounded parsing of exact retained bytes; no network or model call."""
import asyncio
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .document_fetch import stop
from .document_parse_models import ParseLimits, ParseSelection, ParsedDocument, parser_digest
from .document_sources import DocumentError

ERROR_CODES = frozenset({"parse_invalid_request", "parse_invalid_pdf", "parse_encrypted_pdf", "parse_document_page_budget_exceeded", "parse_selected_page_budget_exceeded", "parse_page_not_found", "parse_stream_budget_exceeded", "parse_page_text_budget_exceeded", "parse_total_text_budget_exceeded", "parse_output_budget_exceeded", "parse_input_digest_mismatch", "parse_sandbox_unavailable", "parse_resource_or_process_failure", "parse_invalid_or_unsupported_pdf"})


def validate_result(raw, body, limits, selection):
    record = ParsedDocument.model_validate_json(raw)
    if record.pdf_sha256 != hashlib.sha256(body).hexdigest() or record.pdf_size_bytes != len(body) or record.parser_sha256 != parser_digest() or record.pypdf_version != version("pypdf"):
        raise DocumentError("parse_invalid_output")
    expected = selection.pages if selection.pages is not None else list(range(1, record.document_pages+1))
    if [page.page for page in record.pages] != expected or record.document_pages > limits.document_pages or len(record.pages) > limits.selected_pages:
        raise DocumentError("parse_invalid_output")
    if any(len(page.text)+page.removed_controls > limits.page_text_chars for page in record.pages) or sum(len(page.text)+page.removed_controls for page in record.pages) > limits.total_text_chars:
        raise DocumentError("parse_invalid_output")
    return record


async def parse_document(body: bytes, *, limits=None, selection=None, check=None):
    if sys.platform != "linux":
        raise DocumentError("parse_requires_linux_worker")
    limits, selection = limits or ParseLimits(), selection or ParseSelection()
    if not isinstance(body, bytes) or not 5 <= len(body) <= limits.document_bytes or not body.startswith(b"%PDF-"):
        raise DocumentError("parse_invalid_pdf")
    if selection.pages is not None and len(selection.pages) > limits.selected_pages:
        raise DocumentError("parse_selected_page_budget_exceeded")
    request = json.dumps({"limits": limits.model_dump(), "selection": selection.model_dump(), "pdf_sha256": hashlib.sha256(body).hexdigest()}).encode()
    process = communication = None
    try:
        async with asyncio.timeout(limits.wall_seconds):
            if check:
                await check()
            with TemporaryDirectory(prefix="daedalus-parse-") as directory:
                path = Path(directory)
                (path/"input").mkdir()
                (path/"output").mkdir()
                (path/"input/document.pdf").write_bytes(body)
                output_directory = path/"output"
                environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
                try:
                    process = await asyncio.create_subprocess_exec(sys.executable, "-I", "-B", "-m", "server.assistant.document_parse_child", cwd=output_directory, env=environment, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
                    communication = asyncio.create_task(process.communicate(request))
                    while not communication.done():
                        if check:
                            await check()
                        await asyncio.wait({communication}, timeout=.1)
                    await communication
                    if check:
                        await check()
                    error = output_directory/"error.json"
                    if error.is_file() and error.stat().st_size <= 256:
                        code = json.loads(error.read_bytes()).get("code")
                        if code in ERROR_CODES:
                            raise DocumentError(code)
                    if process.returncode:
                        raise DocumentError("parse_resource_or_process_failure")
                    output = output_directory/"text.json"
                    if not output.is_file() or not 1 <= output.stat().st_size <= limits.output_bytes:
                        raise DocumentError("parse_invalid_output")
                    return validate_result(output.read_bytes(), body, limits, selection)
                finally:
                    if process is not None:
                        await stop(process)
                    if communication is not None:
                        await communication
    except TimeoutError as error:
        raise DocumentError("parse_wall_budget_exceeded") from error
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise DocumentError("parse_invalid_output") from error
