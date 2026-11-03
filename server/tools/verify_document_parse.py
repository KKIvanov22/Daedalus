"""Real source PDF, kernel sandbox and process lifecycle verification.

Run in the document-parser image with no application credentials. PDF fixtures
are explicitly identified controls; the manufacturer result is an actual fetch.
"""
import argparse
import asyncio
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from pypdf import PdfWriter

from server.assistant.document_fetch import fetch_document, stop
from server.assistant.document_parse import parse_document
from server.assistant.document_parse_models import ParseLimits, ParseSelection
from server.assistant.document_sources import DocumentError, DocumentSource


async def sandbox_probe():
    with TemporaryDirectory(prefix="daedalus-parse-probe-") as directory:
        root = Path(directory)
        (root/"input").mkdir(); (root/"output").mkdir()
        (root/"input/document.pdf").write_bytes(b"immutable-input")
        (root/"secret.txt").write_bytes(b"outside-canary")
        environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
        process = await asyncio.create_subprocess_exec(sys.executable, "-I", "-B", str(Path(__file__).with_name("verify_parse_sandbox_child.py")), cwd=root/"output", env=environment, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        try:
            await asyncio.wait_for(process.wait(), 10)
        finally:
            await stop(process)
        assert process.returncode == 0, "Sandbox probe did not complete"
        probe = json.loads((root/"output/probe.json").read_bytes())
        assert all(probe["checks"].values()), probe
        assert (root/"input/document.pdf").read_bytes() == b"immutable-input"
        assert (root/"secret.txt").read_bytes() == b"outside-canary" and not (root/"escape.txt").exists()
        assert (root/"secret.txt").stat().st_mode & 0o777 != 0o777
        return probe


async def verify(source=None, url=None):
    probe = await sandbox_probe()
    # Deliberate valid empty-PDF control, not a manufacturer or specification.
    writer = PdfWriter(); writer.add_blank_page(width=612, height=792)
    stream = BytesIO(); writer.write(stream)
    empty = await parse_document(stream.getvalue())
    assert empty.status == "text_unavailable" and empty.pages[0].text == "" and not empty.ocr_performed
    writer.encrypt("explicit-qa-fixture-password")
    encrypted = BytesIO(); writer.write(encrypted)
    for payload, expected in ((b"%PDF-1.7\nnot a PDF", "parse_invalid_or_unsupported_pdf"), (encrypted.getvalue(), "parse_encrypted_pdf")):
        try:
            await parse_document(payload)
        except DocumentError as error:
            assert error.code == expected, error.code
        else:
            raise AssertionError("An invalid/encrypted control became a successful parse")

    original = asyncio.create_subprocess_exec
    observed = {}

    async def instrument(*args, **kwargs):
        process = await original(*args, **kwargs)
        observed["process"] = process
        return process

    class OwnerCancellation(Exception):
        pass

    async def cancel():
        if "process" in observed:
            process = observed["process"]
            environment = Path(f"/proc/{process.pid}/environ").read_bytes().split(b"\x00")
            forbidden = (b"PARENT_PARSE_SECRET=", b"GEMINI_API_KEY=", b"OPENAI_API_KEY=", b"JWT_SECRET_KEY=", b"DATABASE_URL=", b"AWS_SECRET_ACCESS_KEY=", b"HTTPS_PROXY=")
            assert not any(item.startswith(forbidden) for item in environment)
            raise OwnerCancellation

    with patch.dict(os.environ, {"PARENT_PARSE_SECRET": "parent-only-qa-marker"}), patch("asyncio.create_subprocess_exec", side_effect=instrument):
        try:
            await parse_document(stream.getvalue(), check=cancel)
        except OwnerCancellation:
            pass
        else:
            raise AssertionError("Parser ignored cancellation")
    assert observed["process"].returncode is not None and not Path(f"/proc/{observed['process'].pid}").exists()

    async def stalled(*args, **kwargs):
        process = await original(sys.executable, "-c", "import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)", **kwargs)
        observed["stalled"] = process
        return process

    started = time.monotonic()
    with patch("asyncio.create_subprocess_exec", side_effect=stalled):
        try:
            await parse_document(stream.getvalue(), limits=ParseLimits(wall_seconds=1))
        except DocumentError as error:
            assert error.code == "parse_wall_budget_exceeded", error.code
        else:
            raise AssertionError("Parser ignored its wall deadline")
    assert time.monotonic()-started < 4 and observed["stalled"].returncode == -signal.SIGKILL
    assert not Path(f"/proc/{observed['stalled'].pid}").exists()
    result = {"sandbox_probe": probe, "empty_pdf_control": "text_unavailable", "invalid_and_encrypted_controls": "rejected", "actual_child_cancellation_and_secret_exclusion": "passed", "stalled_child_killed_and_reaped": "passed", "inference_used": False, "specifications_verified": False}
    if source is not None:
        fetched = await fetch_document(source, url)
        parsed = await parse_document(fetched.body)
        assert parsed.pdf_sha256 == fetched.receipt["sha256"] and parsed.pdf_size_bytes == len(fetched.body)
        assert parsed.status == "extracted" and any(page.text.strip() for page in parsed.pages)
        assert all(page.text_sha256 == hashlib.sha256(page.text.encode()).hexdigest() for page in parsed.pages)
        selected = await parse_document(fetched.body, selection=ParseSelection(pages=[1]))
        assert selected.pages[0].text_sha256 == parsed.pages[0].text_sha256 and len(selected.pages) == 1
        try:
            await parse_document(fetched.body, limits=ParseLimits(page_text_chars=1))
        except DocumentError as error:
            assert error.code == "parse_page_text_budget_exceeded", error.code
        else:
            raise AssertionError("The actual document bypassed its text budget")
        result["actual_source"] = {"source_id": source.source_id, "pdf_sha256": parsed.pdf_sha256, "pdf_size_bytes": parsed.pdf_size_bytes, "document_pages": parsed.document_pages, "extracted_pages": len(parsed.pages), "text_chars": sum(len(page.text) for page in parsed.pages), "parser_sha256": parsed.parser_sha256, "pypdf_version": parsed.pypdf_version, "first_page_text_sha256": parsed.pages[0].text_sha256, "page_selection_and_actual_text_budget": "passed"}
    print(json.dumps({"verification": "passed", **result}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--url")
    parser.add_argument("--smoke", action="store_true", help="Only explicit empty-PDF, sandbox and lifecycle controls")
    args = parser.parse_args()
    if args.smoke and (args.source or args.url):
        parser.error("--smoke is control-only; omit --source and --url")
    if not args.smoke and not (args.source and args.url):
        parser.error("Supply explicit --source and --url, or --smoke")
    source = None
    if args.source:
        if args.source.stat().st_size > 16384:
            raise SystemExit("Source policy exceeds the request budget")
        source = DocumentSource.model_validate_json(args.source.read_bytes())
    asyncio.run(verify(source, args.url))


if __name__ == "__main__":
    main()
