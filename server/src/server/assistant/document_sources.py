"""Configured source policy; document text and model arguments grant no trust."""
import hashlib
import ipaddress
import json
import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit

from pydantic import AwareDatetime, Field, field_validator, model_validator

from .dcp import DcpModel


class DocumentError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def decoded_path(value):
    if re.search(r"%(?![0-9a-fA-F]{2})", value):
        raise ValueError("Malformed path escape")
    path = unquote(value, errors="strict")
    if not path.startswith("/") or any(ord(char) < 32 or ord(char) == 127 for char in path) or any(char in path for char in "\\%?#") or "//" in path or any(part in {".", ".."} for part in path.split("/")):
        raise ValueError("Noncanonical document path")
    return path


class SourceOrigin(DcpModel):
    host: Annotated[str, Field(min_length=3, max_length=253)]
    path_prefixes: Annotated[list[Annotated[str, Field(min_length=1, max_length=512)]], Field(min_length=1, max_length=16)]
    query_keys: Annotated[list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]], Field(max_length=16)] = []

    @field_validator("host")
    @classmethod
    def exact_dns_host(cls, value):
        if value != value.lower() or not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", value):
            raise ValueError("Use an exact lowercase ASCII DNS hostname, without wildcards")
        return value

    @field_validator("path_prefixes")
    @classmethod
    def canonical_prefixes(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("Duplicate source path prefix")
        for value in values:
            if decoded_path(value) != value or not value.endswith("/") or not value.isascii():
                raise ValueError("Source prefixes must be canonical ASCII directory paths")
        return values


class DocumentSource(DcpModel):
    source_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
    label: Annotated[str, Field(min_length=1, max_length=128)]
    origins: Annotated[list[SourceOrigin], Field(min_length=1, max_length=16)]

    @model_validator(mode="after")
    def distinct_hosts(self):
        if len({origin.host for origin in self.origins}) != len(self.origins):
            raise ValueError("Configure one rule per exact source host")
        return self

    def digest(self):
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()

    def authorize(self, url):
        try:
            if not isinstance(url, str) or not 1 <= len(url) <= 2048 or not url.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in url) or "\\" in url:
                raise ValueError("Invalid source URL")
            parsed = urlsplit(url)
            if parsed.scheme != "https" or parsed.username is not None or parsed.password is not None or parsed.fragment or parsed.port not in {None, 443} or not parsed.hostname:
                raise ValueError("HTTPS source URL required")
            # Avoid alternate spellings and authority/parser disagreements.
            if parsed.netloc not in {parsed.hostname, parsed.hostname+":443"}:
                raise ValueError("Noncanonical source authority")
            rule = next((origin for origin in self.origins if origin.host == parsed.hostname), None)
            if rule is None or not any(decoded_path(parsed.path).startswith(prefix) for prefix in rule.path_prefixes):
                raise ValueError("Source origin or path is not allowed")
            query = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=16)
            if any(key not in rule.query_keys or any(ord(char) < 32 or ord(char) == 127 for char in key+value) for key, value in query):
                raise ValueError("Source query is not allowed")
            return urlunsplit(("https", rule.host, parsed.path, parsed.query, ""))
        except (ValueError, UnicodeError) as error:
            raise DocumentError("document_source_not_allowed") from error


class DocumentLimits(DcpModel):
    wall_seconds: Annotated[int, Field(strict=True, ge=1, le=120)] = 30
    socket_seconds: Annotated[int, Field(strict=True, ge=1, le=15)] = 5
    cpu_seconds: Annotated[int, Field(strict=True, ge=1, le=30)] = 10
    memory_bytes: Annotated[int, Field(strict=True, ge=128*1024**2, le=1024**3)] = 256*1024**2
    document_bytes: Annotated[int, Field(strict=True, ge=1024, le=32*1024**2)] = 16*1024**2
    redirects: Annotated[int, Field(strict=True, ge=0, le=5)] = 3


class DocumentReceipt(DcpModel):
    schema_: Literal["datasheet_fetch/1"] = Field(alias="schema")
    source_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
    source_policy_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    fetcher_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    requested_url: Annotated[str, Field(min_length=1, max_length=2048)]
    final_url: Annotated[str, Field(min_length=1, max_length=2048)]
    redirects: Annotated[list[Annotated[str, Field(min_length=1, max_length=2048)]], Field(max_length=5)]
    fetched_at: AwareDatetime
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    size_bytes: Annotated[int, Field(strict=True, ge=5, le=32*1024**2)]
    content_type: Literal["application/pdf"]
    peer_address: Annotated[str, Field(min_length=2, max_length=45)]
    status: Literal["unparsed"]
    etag: Annotated[str, Field(max_length=256)] | None = None
    last_modified: Annotated[str, Field(max_length=256)] | None = None


def fetcher_digest():
    digest = hashlib.sha256()
    for name in ("document_sources.py", "document_fetch.py", "document_fetch_child.py"):
        digest.update(name.encode())
        digest.update(Path(__file__).with_name(name).read_bytes())
    return digest.hexdigest()


def public_address(value):
    try:
        address = ipaddress.ip_address(value)
        if not address.is_global or address.is_multicast or address.is_unspecified or address.is_reserved or getattr(address, "ipv4_mapped", None) is not None or "%" in value:
            raise ValueError("Nonpublic address")
        # IPv6 transition mechanisms can encode another endpoint; do not permit
        # them as an alternative path to an internal IPv4 network.
        if address.version == 6 and (address.sixtofour is not None or address.teredo is not None or address in ipaddress.ip_network("64:ff9b::/96") or address in ipaddress.ip_network("64:ff9b:1::/48")):
            raise ValueError("Transition address")
        return str(address)
    except ValueError as error:
        raise DocumentError("document_nonpublic_address") from error
