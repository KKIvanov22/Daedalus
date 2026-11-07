"""Bounded source/citation binding, separate from human semantic review."""
from dataclasses import dataclass
from typing import Protocol

from .spec_models import BoundReview, BoundSource, ReviewContent, SourceReference, TextLocation, stable_digest


class SpecBindingError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class TextWindowProof:
    text_sha256: str
    text_chars: int
    text: str


class SourceResolver(Protocol):
    def resolve(self, source: SourceReference) -> BoundSource: ...
    def text_windows(self, source: SourceReference, locations: list[TextLocation]) -> list[TextWindowProof | None]: ...


def bind_review(content: ReviewContent, resolver: SourceResolver) -> BoundReview:
    # Revalidate a detached copy; mutable Pydantic lists/model_copy are not an
    # alternative route around the transport's strict validators.
    content = ReviewContent.model_validate_json(content.model_dump_json())
    bound = []
    for reference in content.sources:
        source = BoundSource.model_validate_json(resolver.resolve(reference).model_dump_json(by_alias=True))
        if source.document_id != reference.document_id or source.parse_id != reference.parse_id or source.receipt.sha256 != reference.pdf_sha256:
            raise SpecBindingError("spec_source_identity_mismatch")
        citations = [item.location for item in content.citations() if item.document_id == reference.document_id]
        if any(item.page > source.document_pages for item in citations):
            raise SpecBindingError("spec_citation_page_not_found")
        # Validate duplicate citations once. Batch all quote windows for a
        # source rather than making a network/database round trip per quote.
        locations = list({stable_digest(item.model_dump(mode="json")): item for item in citations if isinstance(item, TextLocation)}.values())
        proofs = resolver.text_windows(reference, locations) if locations else []
        if len(proofs) != len(locations):
            raise SpecBindingError("spec_citation_text_not_found")
        for location, proof in zip(locations, proofs, strict=True):
            if proof is None:
                raise SpecBindingError("spec_citation_text_not_found")
            if proof.text_sha256 != location.text_sha256 or location.offset+len(location.quote) > proof.text_chars or proof.text != location.quote:
                raise SpecBindingError("spec_citation_text_mismatch")
        bound.append(source)
    return BoundReview(content=content, sources=bound)
