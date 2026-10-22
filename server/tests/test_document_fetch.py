from email.message import Message
import io
import http.client
import json
import socket
import ssl
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from pydantic import ValidationError
from jsonschema import Draft202012Validator

from server.assistant.document_sources import DocumentError, DocumentLimits, DocumentReceipt, DocumentSource, public_address
from server.assistant.document_fetch_child import PinnedConnection, addresses, retrieve


def source():
    return DocumentSource.model_validate({"source_id": "manufacturer", "label": "Configured source", "origins": [{"host": "docs.example.com", "path_prefixes": ["/datasheets/"]}]})


class Response:
    def __init__(self, body=b"%PDF-1.7\nOwned test bytes", *, status=200, headers=None):
        self.status = status
        self.headers = Message()
        for name, value in headers if headers is not None else [("Content-Type", "application/pdf"), ("Content-Length", str(len(body)))]:
            self.headers[name] = value
        self.body = io.BytesIO(body)
        self.closed = False

    def getheaders(self):
        return list(self.headers.items())

    def read(self, size):
        return self.body.read(size)

    def close(self):
        self.closed = True


class DocumentSourceTests(unittest.TestCase):
    def test_exact_configured_source_and_path_query_policy(self):
        policy = source()
        self.assertEqual(policy.authorize("https://docs.example.com:443/datasheets/part.pdf"), "https://docs.example.com/datasheets/part.pdf")
        for url in ["http://docs.example.com/datasheets/a.pdf", "https://docs.example.com.evil.test/datasheets/a.pdf", "https://user@docs.example.com/datasheets/a.pdf", "https://docs.example.com:444/datasheets/a.pdf", "https://docs.example.com/other/a.pdf", "https://docs.example.com/datasheets/../private/a.pdf", "https://docs.example.com/datasheets/%2e%2e/private/a.pdf", "https://docs.example.com/datasheets/%252e%252e/a.pdf", "https://docs.example.com/datasheets/%0d%0aX:a.pdf", "https://docs.example.com/datasheets/%ZZ.pdf", "https://docs.example.com/datasheets/a.pdf?token=private", "https://docs.example.com/datasheets/a.pdf#x", "https://docs.example.com\\@127.0.0.1/datasheets/a.pdf", "https://DOCS.example.com/datasheets/a.pdf", " https://docs.example.com/datasheets/a.pdf"]:
            with self.subTest(url=url), self.assertRaises(DocumentError) as raised:
                policy.authorize(url)
            self.assertEqual(raised.exception.code, "document_source_not_allowed")
        config = policy.model_dump()
        config["origins"][0]["query_keys"] = ["version"]
        allowed = DocumentSource.model_validate(config)
        self.assertTrue(allowed.authorize("https://docs.example.com/datasheets/a.pdf?version=2").endswith("version=2"))
        self.assertNotEqual(allowed.digest(), policy.digest())
        self.assertEqual(DocumentSource.model_validate(policy.model_dump()).digest(), policy.digest())

    def test_configuration_limits_and_unknown_fields_are_strict(self):
        for updates in [{"wall_seconds": True}, {"redirects": 6}, {"document_bytes": 33*1024**2}, {"socket_seconds": 0}, {"memory_bytes": "123"}, {"disable_tls": True}]:
            with self.subTest(updates=updates), self.assertRaises(ValidationError):
                DocumentLimits(**updates)
        for host in ["*.example.com", "localhost", "127.0.0.1", "DOCS.example.com", "docs.example.com."]:
            config = source().model_dump(); config["origins"][0]["host"] = host
            with self.subTest(host=host), self.assertRaises(ValidationError):
                DocumentSource.model_validate(config)

    def test_nonpublic_and_transition_addresses_are_rejected(self):
        for address in ["127.0.0.1", "0.0.0.0", "10.2.3.4", "169.254.169.254", "172.16.0.1", "192.168.1.1", "100.64.0.1", "192.0.2.1", "224.0.0.1", "::1", "fc00::1", "fe80::1%eth0", "ff02::1", "::ffff:8.8.8.8", "64:ff9b::808:808", "2002:0808:0808::1", "2001:0000:4136:e378:8000:63bf:3fff:fdd2"]:
            with self.subTest(address=address), self.assertRaises(DocumentError):
                public_address(address)
        self.assertEqual(public_address("8.8.8.8"), "8.8.8.8")
        self.assertEqual(public_address("2606:4700:4700::1111"), "2606:4700:4700::1111")

    def test_mixed_dns_answers_fail_before_connection_and_duplicates_are_bounded(self):
        rows = lambda values: [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (value, 443)) for value in values]
        with patch("socket.getaddrinfo", return_value=rows(["8.8.8.8", "127.0.0.1"])), self.assertRaises(DocumentError):
            addresses("docs.example.com")
        with patch("socket.getaddrinfo", return_value=rows(["8.8.8.8"]*3)):
            self.assertEqual(addresses("docs.example.com"), ["8.8.8.8"])

    def test_tls_connects_numeric_validated_peer_with_original_sni_and_no_second_dns(self):
        raw, tls, context = Mock(), Mock(), Mock()
        context.wrap_socket.return_value = tls
        tls.getpeername.return_value = ("8.8.8.8", 443)
        with patch("ssl.create_default_context", return_value=context), patch("socket.socket", return_value=raw), patch("socket.getaddrinfo", side_effect=AssertionError("second DNS lookup")):
            connection = PinnedConnection("docs.example.com", "8.8.8.8", 3)
            connection.connect()
        raw.connect.assert_called_once_with(("8.8.8.8", 443))
        context.wrap_socket.assert_called_once_with(raw, server_hostname="docs.example.com")
        context.set_alpn_protocols.assert_called_once_with(["http/1.1"])

    def test_real_tls_context_requires_certificates_and_peer_mismatch_closes_sockets(self):
        connection = PinnedConnection("docs.example.com", "8.8.8.8", 3)
        self.assertTrue(connection._context.check_hostname)
        self.assertEqual(connection._context.verify_mode, ssl.CERT_REQUIRED)
        raw, tls = Mock(), Mock()
        tls.getpeername.return_value = ("1.1.1.1", 443)
        connection._context = Mock()
        connection._context.wrap_socket.return_value = tls
        with patch("socket.socket", return_value=raw), self.assertRaises(DocumentError) as raised:
            connection.connect()
        self.assertEqual(raised.exception.code, "document_peer_mismatch")
        raw.close.assert_called_once(); tls.close.assert_called_once()


class DocumentResponseTests(unittest.TestCase):
    url = "https://docs.example.com/datasheets/part.pdf"

    def run_fetch(self, response, *, limits=None, policy=None):
        connection = Mock(); connection.getresponse.return_value = response
        with patch("server.assistant.document_fetch_child.addresses", return_value=["8.8.8.8"]), patch("server.assistant.document_fetch_child.PinnedConnection", return_value=connection):
            try:
                result = retrieve(policy or source(), self.url, limits or DocumentLimits())
            finally:
                self.assertTrue(response.closed)
                connection.close.assert_called()
        return result, connection

    def test_exact_bytes_digest_and_source_receipt_never_claim_verified_specs(self):
        response = Response(headers=[("Content-Type", "application/pdf; charset=binary"), ("ETag", '"revision"'), ("Last-Modified", "Wed, 01 Oct 2025 00:00:00 GMT")])
        (body, receipt), connection = self.run_fetch(response)
        import hashlib
        self.assertEqual(receipt["sha256"], hashlib.sha256(body).hexdigest())
        self.assertEqual(receipt["size_bytes"], len(body))
        self.assertEqual(receipt["source_policy_sha256"], source().digest())
        self.assertEqual(receipt["status"], "unparsed")
        self.assertEqual(receipt["etag"], '"revision"')
        headers = connection.request.call_args.kwargs["headers"]
        self.assertNotIn("Authorization", headers)
        self.assertEqual(headers["Accept-Encoding"], "identity")
        schema = json.loads((Path(__file__).resolve().parents[2]/"docs/assistant/datasheet_fetch.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema, DocumentReceipt.model_json_schema(by_alias=True))
        Draft202012Validator(schema).validate(receipt)
        with self.assertRaises(ValidationError):
            DocumentReceipt.model_validate({**receipt, "status": "verified"})

    def test_invalid_bodies_headers_and_framing_are_rejected(self):
        cases = [
            (Response(status=403), "document_http_status"),
            (Response(body=b"<html>not a pdf</html>"), "document_pdf_header"),
            (Response(headers=[("Content-Type", "text/html")]), "document_content_type"),
            (Response(headers=[("Content-Type", "application/pdf"), ("Content-Encoding", "gzip")]), "document_content_encoding"),
            (Response(headers=[("Content-Type", "application/pdf"), ("Content-Length", "-1")]), "document_invalid_framing"),
            (Response(headers=[("Content-Type", "application/pdf"), ("Content-Length", "100"), ("Content-Length", "100")]), "document_invalid_framing"),
            (Response(headers=[("Content-Type", "application/pdf"), ("Content-Length", "100"), ("Transfer-Encoding", "chunked")]), "document_invalid_framing"),
            (Response(headers=[("Content-Type", "application/pdf"), ("Transfer-Encoding", "gzip")]), "document_invalid_framing"),
            (Response(headers=[("Content-Type", "application/pdf"), ("Content-Length", str(64*1024**2))]), "document_bytes_exceeded"),
            (Response(headers=[("Content-Type", "application/pdf"), ("Content-Length", "100")]), "document_incomplete"),
            (Response(body=b"%PDF-"+b"x"*1024, headers=[("Content-Type", "application/pdf")]), "document_bytes_exceeded"),
        ]
        for response, code in cases:
            with self.subTest(code=code), self.assertRaises(DocumentError) as raised:
                self.run_fetch(response, limits=DocumentLimits(document_bytes=1024))
            self.assertEqual(raised.exception.code, code)

    def test_redirect_is_reauthorized_before_dns_or_connection(self):
        response = Response(status=302, headers=[("Location", "https://127.0.0.1/private.pdf")])
        with patch("server.assistant.document_fetch_child.addresses", return_value=["8.8.8.8"]) as dns, patch("server.assistant.document_fetch_child.PinnedConnection") as connection:
            connection.return_value.getresponse.return_value = response
            with self.assertRaises(DocumentError) as raised:
                retrieve(source(), self.url, DocumentLimits())
            self.assertEqual(raised.exception.code, "document_source_not_allowed")
            self.assertEqual(dns.call_count, 1)
        self.assertTrue(response.closed)

    def test_allowed_redirects_and_loop_bounds(self):
        first = Response(status=302, headers=[("Location", "new.pdf")])
        second = Response()
        connection = Mock(); connection.getresponse.side_effect = [first, second]
        with patch("server.assistant.document_fetch_child.addresses", return_value=["8.8.8.8"]), patch("server.assistant.document_fetch_child.PinnedConnection", return_value=connection):
            _, receipt = retrieve(source(), self.url, DocumentLimits())
        self.assertEqual(receipt["redirects"], [self.url])
        self.assertEqual(receipt["final_url"], "https://docs.example.com/datasheets/new.pdf")
        response = Response(status=302, headers=[("Location", self.url)])
        with self.assertRaises(DocumentError) as raised:
            self.run_fetch(response)
        self.assertEqual(raised.exception.code, "document_redirect_loop")

    def test_header_budget_and_untrusted_metadata_do_not_escape_the_receipt(self):
        response = Response(headers=[("Content-Type", "application/pdf"), ("X-Large", "x"*65536)])
        with self.assertRaises(DocumentError) as raised:
            self.run_fetch(response)
        self.assertEqual(raised.exception.code, "document_headers_exceeded")
        response = Response(headers=[("Content-Type", "application/pdf"), ("ETag", "x"*257), ("Last-Modified", "unsafe\x01value")])
        (_, receipt), _ = self.run_fetch(response)
        self.assertNotIn("etag", receipt); self.assertNotIn("last_modified", receipt)

    def test_truncated_http_body_uses_a_fixed_error_and_closes_the_response(self):
        response = Response()
        response.read = Mock(side_effect=http.client.IncompleteRead(b"remote body never retained", 100))
        with self.assertRaises(DocumentError) as raised:
            self.run_fetch(response)
        self.assertEqual(str(raised.exception), "document_incomplete")


if __name__ == "__main__":
    unittest.main()
