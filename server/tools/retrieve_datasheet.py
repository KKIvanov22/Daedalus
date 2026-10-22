"""Retrieve an explicitly allowed PDF in the isolated Linux document child.

Run inside the server image without application credentials. The policy and URL
are supplied explicitly; there is no built-in source or component catalog.
"""
import argparse
import asyncio
import json
from pathlib import Path

from server.assistant.document_fetch import fetch_document
from server.assistant.document_sources import DocumentSource


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Explicit source-policy JSON file")
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True, type=Path, help="New directory for exact PDF bytes and retrieval receipt")
    args = parser.parse_args()
    if args.source.stat().st_size > 16384:
        raise SystemExit("Source policy exceeds the request budget")
    source = DocumentSource.model_validate_json(args.source.read_bytes())
    if args.output.exists():
        raise SystemExit("Output directory already exists; existing data will not be replaced")
    result = asyncio.run(fetch_document(source, args.url))
    args.output.mkdir(parents=False, exist_ok=False)
    try:
        (args.output/"document.pdf").write_bytes(result.body)
        (args.output/"receipt.json").write_text(json.dumps(result.receipt, indent=2, ensure_ascii=True)+"\n", encoding="ascii")
    except BaseException:
        for name in ("document.pdf", "receipt.json"):
            (args.output/name).unlink(missing_ok=True)
        args.output.rmdir()
        raise
    print(json.dumps(result.receipt, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
