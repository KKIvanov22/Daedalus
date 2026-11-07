"""Bounded private S3 read; no document interpretation or database credentials."""
import hashlib
import json
from pathlib import Path
import sys
from typing import Annotated

from pydantic import Field

from .dcp import DcpModel
from .document_sources import DocumentError


class PdfReadRequest(DcpModel):
    key: Annotated[str, Field(min_length=1, max_length=1024)]
    size: Annotated[int, Field(strict=True, ge=5, le=32*1024**2)]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def main():
    import resource
    from server.services.object_storage import ObjectNotFoundError, ObjectReadBudgetError, S3ObjectStorage, S3StorageSettings
    try:
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            raise DocumentError("parse_invalid_read_request")
        request = PdfReadRequest.model_validate_json(raw)
        resource.setrlimit(resource.RLIMIT_AS, (384*1024**2, 384*1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
        resource.setrlimit(resource.RLIMIT_FSIZE, (request.size, request.size))
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        storage = S3ObjectStorage(S3StorageSettings.from_environment(), read_timeout=5, max_attempts=1)
        body = storage.get(key=request.key, max_bytes=request.size)
        if len(body) != request.size or hashlib.sha256(body).hexdigest() != request.sha256 or not body.startswith(b"%PDF-"):
            raise DocumentError("parse_pdf_integrity_failed")
        with Path("document.pdf").open("xb") as output:
            output.write(body)
    except ObjectNotFoundError:
        Path("error.json").write_text('{"code":"parse_pdf_missing"}')
        raise SystemExit(1)
    except ObjectReadBudgetError:
        Path("error.json").write_text('{"code":"parse_pdf_integrity_failed"}')
        raise SystemExit(1)
    except DocumentError as error:
        Path("error.json").write_text(json.dumps({"code": error.code}))
        raise SystemExit(1)
    except Exception:
        Path("error.json").write_text('{"code":"parse_pdf_storage_unavailable"}')
        raise SystemExit(1)


if __name__ == "__main__":
    main()
