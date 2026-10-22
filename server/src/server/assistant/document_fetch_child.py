"""Credential-free Linux HTTPS child. Only fixed PDF/receipt files are written."""
from datetime import datetime, timezone
import hashlib
import http.client
import json
from pathlib import Path
import socket
import ssl
import sys
from urllib.parse import urljoin, urlsplit

from .document_sources import DocumentError, DocumentLimits, DocumentReceipt, DocumentSource, fetcher_digest, public_address


def addresses(host):
    try:
        rows = socket.getaddrinfo(host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    except OSError as error:
        raise DocumentError("document_dns_unavailable") from error
    if not rows or len(rows) > 64:
        raise DocumentError("document_dns_unavailable")
    # Reject mixed public/private answers as a whole; never choose around a
    # private answer. Connect only to a numeric validated address afterwards.
    values = list(dict.fromkeys(public_address(row[4][0]) for row in rows))
    return values[:8]


class PinnedConnection(http.client.HTTPSConnection):
    def __init__(self, host, address, seconds):
        context = ssl.create_default_context()
        context.set_alpn_protocols(["http/1.1"])
        super().__init__(host, 443, timeout=seconds, context=context)
        self.address = public_address(address)

    def connect(self):
        family = socket.AF_INET6 if ":" in self.address else socket.AF_INET
        raw = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        try:
            raw.settimeout(self.timeout)
            # Numeric address only: no second hostname lookup, proxy or tunnel.
            raw.connect((self.address, 443))
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
            if public_address(self.sock.getpeername()[0]) != self.address:
                raise DocumentError("document_peer_mismatch")
        except BaseException:
            if self.sock is not None:
                self.sock.close()
            raw.close()
            raise


def retrieve(source, url, limits):
    requested = source.authorize(url)
    current, chain = requested, []
    for hop in range(limits.redirects+1):
        current = source.authorize(current)
        parsed = urlsplit(current)
        connection = response = None
        for address in addresses(parsed.hostname):
            connection = PinnedConnection(parsed.hostname, address, limits.socket_seconds)
            try:
                connection.request("GET", parsed.path+("?"+parsed.query if parsed.query else ""), headers={"Host": parsed.hostname, "Accept": "application/pdf", "Accept-Encoding": "identity", "User-Agent": "Daedalus-Datasheet/1", "Connection": "close"})
                response = connection.getresponse()
                break
            except (OSError, http.client.HTTPException):
                connection.close()
        if response is None:
            raise DocumentError("document_https_unavailable")
        try:
            headers = response.getheaders()
            if sum(len(key)+len(value)+4 for key, value in headers) > 65536:
                raise DocumentError("document_headers_exceeded")
            if response.status in {301, 302, 303, 307, 308}:
                locations = response.headers.get_all("Location", [])
                if hop == limits.redirects or len(locations) != 1:
                    raise DocumentError("document_redirect_limit")
                following = source.authorize(urljoin(current, locations[0]))
                if following in chain or following == current:
                    raise DocumentError("document_redirect_loop")
                chain.append(current)
                current = following
                continue
            if response.status != 200:
                raise DocumentError("document_http_status")
            types = response.headers.get_all("Content-Type", [])
            encodings = response.headers.get_all("Content-Encoding", [])
            transfers = response.headers.get_all("Transfer-Encoding", [])
            lengths = response.headers.get_all("Content-Length", [])
            if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/pdf":
                raise DocumentError("document_content_type")
            if encodings and (len(encodings) != 1 or encodings[0].strip().lower() != "identity"):
                raise DocumentError("document_content_encoding")
            if len(lengths) > 1 or transfers and (len(transfers) != 1 or transfers[0].strip().lower() != "chunked" or lengths):
                raise DocumentError("document_invalid_framing")
            if lengths and (not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 12):
                raise DocumentError("document_invalid_framing")
            expected = int(lengths[0]) if lengths else None
            if expected is not None and (expected < 5 or expected > limits.document_bytes):
                raise DocumentError("document_bytes_exceeded")
            body = bytearray()
            try:
                while chunk := response.read(min(65536, limits.document_bytes+1-len(body))):
                    body.extend(chunk)
                    if len(body) > limits.document_bytes:
                        raise DocumentError("document_bytes_exceeded")
            except (OSError, http.client.IncompleteRead) as error:
                raise DocumentError("document_incomplete") from error
            if expected is not None and len(body) != expected:
                raise DocumentError("document_incomplete")
            if not body.startswith(b"%PDF-"):
                raise DocumentError("document_pdf_header")
            receipt = {"schema": "datasheet_fetch/1", "source_id": source.source_id, "source_policy_sha256": source.digest(), "fetcher_sha256": fetcher_digest(), "requested_url": requested, "final_url": current, "redirects": chain, "fetched_at": datetime.now(timezone.utc).isoformat(), "sha256": hashlib.sha256(body).hexdigest(), "size_bytes": len(body), "content_type": "application/pdf", "peer_address": address, "status": "unparsed"}
            # These are source metadata, never privileged instructions. Omit
            # ambiguous/oversized headers instead of retaining arbitrary logs.
            for name in ("ETag", "Last-Modified"):
                values = response.headers.get_all(name, [])
                if len(values) == 1 and len(values[0]) <= 256 and all(ord(char) >= 32 and ord(char) != 127 for char in values[0]):
                    receipt[name.lower().replace("-", "_")] = values[0]
            return bytes(body), DocumentReceipt.model_validate(receipt).model_dump(mode="json", by_alias=True, exclude_none=True)
        finally:
            response.close()
            connection.close()
    raise DocumentError("document_redirect_limit")


def main():
    import resource
    try:
        raw = sys.stdin.buffer.read(16385)
        if len(raw) > 16384:
            raise DocumentError("document_request_exceeded")
        request = json.loads(raw)
        if set(request) != {"source", "url", "limits"}:
            raise DocumentError("document_invalid_request")
        limits = DocumentLimits.model_validate(request["limits"])
        resource.setrlimit(resource.RLIMIT_AS, (limits.memory_bytes, limits.memory_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds))
        resource.setrlimit(resource.RLIMIT_FSIZE, (limits.document_bytes+16384, limits.document_bytes+16384))
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
        body, receipt = retrieve(DocumentSource.model_validate(request["source"]), request["url"], limits)
        Path("document.pdf").write_bytes(body)
        Path("receipt.json").write_text(json.dumps(receipt, ensure_ascii=True), encoding="ascii")
    except DocumentError as error:
        Path("error.json").write_text(json.dumps({"code": error.code}), encoding="ascii")
        raise SystemExit(1)
    except Exception:
        Path("error.json").write_text('{"code":"document_fetch_failed"}', encoding="ascii")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
