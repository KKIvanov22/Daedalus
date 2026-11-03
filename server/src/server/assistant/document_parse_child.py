"""Fixed-input PDF child. Text is untrusted, never an engineering conclusion."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import unicodedata

from .document_parse_models import ParseLimits, ParseSelection, ParsedDocument, parser_digest
from .document_parse_sandbox import restrict_parser
from .document_sources import DocumentError


def extract(path, limits, selection, *, sandbox, parser_sha256, pypdf_version):
    from pypdf import PdfReader
    body = path.read_bytes()
    if not 5 <= len(body) <= limits.document_bytes or not body.startswith(b"%PDF-"):
        raise DocumentError("parse_invalid_pdf")
    reader = PdfReader(path, strict=True)
    if reader.is_encrypted:
        raise DocumentError("parse_encrypted_pdf")
    count = len(reader.pages)
    if not 1 <= count <= limits.document_pages:
        raise DocumentError("parse_document_page_budget_exceeded")
    numbers = selection.pages if selection.pages is not None else list(range(1, count+1))
    if len(numbers) > limits.selected_pages:
        raise DocumentError("parse_selected_page_budget_exceeded")
    if numbers[-1] > count:
        raise DocumentError("parse_page_not_found")
    pages, stream_bytes, text_chars = [], 0, 0
    for number in numbers:
        page = reader.pages[number-1]
        contents = page.get_contents()
        # Decompression itself is covered by the child's OS memory/CPU limits.
        data = contents.get_data() if contents is not None else b""
        stream_bytes += len(data)
        if len(data) > limits.page_stream_bytes or stream_bytes > limits.total_stream_bytes:
            raise DocumentError("parse_stream_budget_exceeded")
        del data
        raw = page.extract_text(extraction_mode="plain") or ""
        if len(raw) > limits.page_text_chars:
            raise DocumentError("parse_page_text_budget_exceeded")
        text_chars += len(raw)
        if text_chars > limits.total_text_chars:
            raise DocumentError("parse_total_text_budget_exceeded")
        # Preserve source characters/whitespace; remove control, formatting and
        # surrogate codepoints. The count makes this lossy step explicit.
        text = "".join(char for char in raw if char in "\t\n\r" or unicodedata.category(char) not in {"Cc", "Cf", "Cs"})
        encoded = text.encode("utf-8")
        pages.append({"page": number, "text": text, "text_sha256": hashlib.sha256(encoded).hexdigest(), "text_bytes": len(encoded), "removed_controls": len(raw)-len(text), "status": "extracted" if text.strip() else "no_text"})
    record = ParsedDocument.model_validate({"schema": "datasheet_text/1", "pdf_sha256": hashlib.sha256(body).hexdigest(), "pdf_size_bytes": len(body), "parser_sha256": parser_sha256, "pypdf_version": pypdf_version, "parsed_at": datetime.now(timezone.utc), "document_pages": count, "pages": pages, "status": "extracted" if any(page["status"] == "extracted" for page in pages) else "text_unavailable", "sandbox": sandbox})
    if len(record.model_dump_json(by_alias=True).encode()) > limits.output_bytes:
        raise DocumentError("parse_output_budget_exceeded")
    return record


def write_new(name, raw):
    with Path(name).open("xb") as stream:
        stream.write(raw)


def main():
    import resource
    from importlib.metadata import version
    try:
        raw = sys.stdin.buffer.read(16385)
        if len(raw) > 16384:
            raise DocumentError("parse_invalid_request")
        request = json.loads(raw)
        if set(request) != {"limits", "selection", "pdf_sha256"}:
            raise DocumentError("parse_invalid_request")
        limits = ParseLimits.model_validate(request["limits"])
        selection = ParseSelection.model_validate(request["selection"])
        resource.setrlimit(resource.RLIMIT_AS, (limits.memory_bytes, limits.memory_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds))
        resource.setrlimit(resource.RLIMIT_FSIZE, (limits.output_bytes, limits.output_bytes))
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        import pypdf  # Load code before restricting files, never before limits.
        digest, engine = parser_digest(), version("pypdf")
        sandbox = restrict_parser(Path.cwd(), input_directory=Path.cwd().parent/"input")
        record = extract(Path.cwd().parent/"input/document.pdf", limits, selection, sandbox=sandbox, parser_sha256=digest, pypdf_version=engine)
        if record.pdf_sha256 != request["pdf_sha256"]:
            raise DocumentError("parse_input_digest_mismatch")
        write_new("text.json", record.model_dump_json(by_alias=True).encode())
    except DocumentError as error:
        write_new("error.json", json.dumps({"code": error.code}).encode("ascii"))
        raise SystemExit(1)
    except MemoryError:
        write_new("error.json", b'{"code":"parse_resource_or_process_failure"}')
        raise SystemExit(1)
    except Exception:
        write_new("error.json", b'{"code":"parse_invalid_or_unsupported_pdf"}')
        raise SystemExit(1)


if __name__ == "__main__":
    main()
