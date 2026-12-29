"""The events the services publish, and the streams they travel on."""

from rag_contracts.events.document_ingested import EVENT_TYPE, DocumentIngested
from rag_contracts.events.indexing_results import (
    INDEXED_EVENT_TYPE,
    INDEXING_FAILED_EVENT_TYPE,
    DocumentIndexed,
    DocumentIndexingFailed,
)

# One stream per direction, entries told apart by their `event_type` field. A
# name is a wire fact like a field name, so it lives here and not in a service.
# `STREAM_NAME` goes from ingestion to retrieval (ADR 0007), and
# `RESULT_STREAM_NAME` carries retrieval's reports back (ADR 0012).
STREAM_NAME = "documents.events"
RESULT_STREAM_NAME = "documents.indexing"

__all__ = [
    "EVENT_TYPE",
    "INDEXED_EVENT_TYPE",
    "INDEXING_FAILED_EVENT_TYPE",
    "RESULT_STREAM_NAME",
    "STREAM_NAME",
    "DocumentIndexed",
    "DocumentIndexingFailed",
    "DocumentIngested",
]
