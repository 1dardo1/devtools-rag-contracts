"""`DocumentIndexed` and `DocumentIndexingFailed`: what became of a document.

Published by the retrieval service and consumed by the ingestion service, on
their own stream. Delivery is at-least-once and unordered, so a consumer must be
idempotent: `document_id` and the status the document already has are what
recognise a repeat. A temporary failure is not reported at all: the input is left
unacknowledged and delivered again.

The models describe the *payload*; `event_type` travels beside it, as its own
field of the stream entry. ADR 0012 records why each choice below was made.
"""

from typing import Annotated, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

# Constants, never derived from the class names, as for `DocumentIngested`.
INDEXED_EVENT_TYPE: Final = "DocumentIndexed"
INDEXING_FAILED_EVENT_TYPE: Final = "DocumentIndexingFailed"


class DocumentIndexed(BaseModel):
    """The payload of a `DocumentIndexed` event: the document is searchable."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    schema_version: Literal[1] = 1
    document_id: UUID


class DocumentIndexingFailed(BaseModel):
    """The payload of a `DocumentIndexingFailed` event: retrying would not help."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    schema_version: Literal[1] = 1
    document_id: UUID
    # A string, not a closed enum, for the reason `doc_type` is one: a new value
    # must not make an older consumer refuse the report. Today the producer writes
    # `content_not_found`, `hash_mismatch`, `not_text` or `empty_document`. A
    # consumer must never branch exhaustively on this field.
    reason: Annotated[str, StringConstraints(pattern=r"^[a-z_]+$")]


__all__ = [
    "INDEXED_EVENT_TYPE",
    "INDEXING_FAILED_EVENT_TYPE",
    "DocumentIndexed",
    "DocumentIndexingFailed",
]
