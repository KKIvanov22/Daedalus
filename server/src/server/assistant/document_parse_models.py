"""Bounded, page-indexed source text. Extraction grants no specification trust."""
import hashlib
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal
import unicodedata

from pydantic import AwareDatetime, ConfigDict, Field, field_validator, model_validator

from .dcp import DcpModel

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
PageNumber = Annotated[int, Field(strict=True, ge=1, le=10000)]


class ParseLimits(DcpModel):
    wall_seconds: Annotated[int, Field(strict=True, ge=1, le=120)] = 30
    cpu_seconds: Annotated[int, Field(strict=True, ge=1, le=60)] = 15
    memory_bytes: Annotated[int, Field(strict=True, ge=256*1024**2, le=1024**3)] = 512*1024**2
    document_bytes: Annotated[int, Field(strict=True, ge=1024, le=32*1024**2)] = 16*1024**2
    document_pages: Annotated[int, Field(strict=True, ge=1, le=10000)] = 2000
    selected_pages: Annotated[int, Field(strict=True, ge=1, le=500)] = 200
    page_text_chars: Annotated[int, Field(strict=True, ge=1, le=200000)] = 50000
    total_text_chars: Annotated[int, Field(strict=True, ge=1, le=2000000)] = 500000
    page_stream_bytes: Annotated[int, Field(strict=True, ge=1, le=32*1024**2)] = 8*1024**2
    total_stream_bytes: Annotated[int, Field(strict=True, ge=1, le=128*1024**2)] = 32*1024**2
    output_bytes: Annotated[int, Field(strict=True, ge=1024, le=16*1024**2)] = 8*1024**2

    @model_validator(mode="after")
    def fit_one_page(self):
        if self.page_text_chars > self.total_text_chars or self.page_stream_bytes > self.total_stream_bytes:
            raise ValueError("Per-page budgets must fit the total budget")
        return self


class ParseSelection(DcpModel):
    pages: Annotated[list[PageNumber], Field(min_length=1, max_length=500)] | None = None

    @model_validator(mode="after")
    def ordered_unique(self):
        if self.pages is not None and self.pages != sorted(set(self.pages)):
            raise ValueError("Select unique pages in increasing order")
        return self


class ParsedPage(DcpModel):
    page: PageNumber
    text: Annotated[str, Field(max_length=200000)]
    text_sha256: Sha256
    text_bytes: Annotated[int, Field(strict=True, ge=0, le=800000)]
    removed_controls: Annotated[int, Field(strict=True, ge=0)]
    status: Literal["extracted", "no_text"]

    @model_validator(mode="after")
    def text_binding(self):
        if any(char not in "\t\n\r" and unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in self.text):
            raise ValueError("Page text has unnormalized control characters")
        raw = self.text.encode("utf-8")
        if self.text_bytes != len(raw) or self.text_sha256 != hashlib.sha256(raw).hexdigest():
            raise ValueError("Page text does not match its hash/size")
        if self.status != ("extracted" if self.text.strip() else "no_text"):
            raise ValueError("Page status does not match its text")
        return self


class ParseSandbox(DcpModel):
    filesystem: Literal["landlock"] = "landlock"
    landlock_abi: Annotated[int, Field(strict=True, ge=1)]
    syscalls: Literal["deny_network_process_truncate/1"] = "deny_network_process_truncate/1"


class ParsedDocument(DcpModel):
    model_config = ConfigDict(populate_by_name=False, validate_by_name=False, validate_by_alias=True)
    schema_: Literal["datasheet_text/1"] = Field(alias="schema")
    pdf_sha256: Sha256
    pdf_size_bytes: Annotated[int, Field(strict=True, ge=5, le=32*1024**2)]
    parser_sha256: Sha256
    pypdf_version: Annotated[str, Field(min_length=1, max_length=64)]
    parsed_at: Annotated[AwareDatetime, Field(strict=True)]
    document_pages: PageNumber
    pages: Annotated[list[ParsedPage], Field(min_length=1, max_length=500)]
    status: Literal["extracted", "text_unavailable"]
    interpretation: Literal["unverified_source_text"] = "unverified_source_text"
    normalization: Literal["unicode_controls_removed/1"] = "unicode_controls_removed/1"
    ocr_performed: Literal[False] = False
    layout_reconstructed: Literal[False] = False
    sandbox: ParseSandbox

    @field_validator("ocr_performed", "layout_reconstructed", mode="before")
    @classmethod
    def false_only(cls, value):
        if value is not False:
            raise ValueError("This parser does not perform OCR or reconstruct layout")
        return value

    @model_validator(mode="after")
    def page_binding(self):
        numbers = [page.page for page in self.pages]
        if numbers != sorted(set(numbers)) or numbers[-1] > self.document_pages:
            raise ValueError("Parsed pages must be unique, ordered and in range")
        if self.status != ("extracted" if any(page.status == "extracted" for page in self.pages) else "text_unavailable"):
            raise ValueError("Document status does not match its pages")
        return self


def parser_digest():
    digest = hashlib.sha256()
    digest.update(version("pypdf").encode())
    for name in ("document_parse_models.py", "document_parse.py", "document_parse_child.py", "document_parse_sandbox.py"):
        digest.update(name.encode())
        digest.update(Path(__file__).with_name(name).read_bytes())
    return digest.hexdigest()
