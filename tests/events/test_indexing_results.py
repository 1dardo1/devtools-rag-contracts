"""The two reports retrieval publishes about indexing a document. ADR 0012."""

from typing import Any

import pytest
from pydantic import ValidationError

from rag_contracts.events import (
    EVENT_TYPE,
    INDEXED_EVENT_TYPE,
    INDEXING_FAILED_EVENT_TYPE,
    RESULT_STREAM_NAME,
    STREAM_NAME,
    DocumentIndexed,
    DocumentIndexingFailed,
)

_ID = "2f6b3c1e-6a3e-4c55-9d3f-7b6a1f0e9c42"
_INDEXED: dict[str, Any] = {"document_id": _ID}
_FAILED: dict[str, Any] = {"document_id": _ID, "reason": "hash_mismatch"}

_BOTH = [(DocumentIndexed, _INDEXED), (DocumentIndexingFailed, _FAILED)]
type _Report = type[DocumentIndexed] | type[DocumentIndexingFailed]


@pytest.mark.parametrize(("model", "payload"), _BOTH)
class TestBothReports:
    def test_the_producer_writes_these_fields_and_no_others(
        self, model: _Report, payload: dict[str, Any]
    ) -> None:
        written = model.model_validate(payload).model_dump(mode="json")

        assert written == {"schema_version": 1, **payload}

    def test_it_survives_a_round_trip_through_json(
        self, model: _Report, payload: dict[str, Any]
    ) -> None:
        event = model.model_validate(payload)

        assert model.model_validate_json(event.model_dump_json()) == event

    def test_it_is_immutable(self, model: _Report, payload: dict[str, Any]) -> None:
        event = model.model_validate(payload)

        with pytest.raises(ValidationError):
            event.schema_version = 1

    def test_a_field_added_later_is_ignored(
        self, model: _Report, payload: dict[str, Any]
    ) -> None:
        event = model.model_validate({**payload, "chunk_count": 12})

        assert not hasattr(event, "chunk_count")

    @pytest.mark.parametrize(
        "changes", [{"schema_version": 2}, {"document_id": "not-a-uuid"}]
    )
    def test_a_later_version_or_a_bad_id_is_refused(
        self, model: _Report, payload: dict[str, Any], changes: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            model.model_validate({**payload, **changes})

    def test_a_document_id_is_required(
        self, model: _Report, payload: dict[str, Any]
    ) -> None:
        without = {k: v for k, v in payload.items() if k != "document_id"}

        with pytest.raises(ValidationError):
            model.model_validate(without)


class TestTheReason:
    @pytest.mark.parametrize(
        "reason",
        [
            "content_not_found",
            "hash_mismatch",
            "not_text",
            "empty_document",
            # Open on purpose: a new value must not stop an older consumer.
            "retries_exhausted",
        ],
    )
    def test_any_lowercase_word_is_accepted(self, reason: str) -> None:
        event = DocumentIndexingFailed.model_validate({**_FAILED, "reason": reason})

        assert event.reason == reason

    @pytest.mark.parametrize("bad", ["", "Hash mismatch", "hash-mismatch", "http404"])
    def test_free_text_is_refused(self, bad: str) -> None:
        with pytest.raises(ValidationError):
            DocumentIndexingFailed.model_validate({**_FAILED, "reason": bad})

    def test_a_failure_without_a_reason_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            DocumentIndexingFailed.model_validate(_INDEXED)


class TestTheNamesOnTheWire:
    def test_the_event_types_are_literal_strings(self) -> None:
        assert INDEXED_EVENT_TYPE == "DocumentIndexed"
        assert INDEXING_FAILED_EVENT_TYPE == "DocumentIndexingFailed"
        assert EVENT_TYPE == "DocumentIngested"

    def test_reports_travel_on_their_own_stream(self) -> None:
        assert RESULT_STREAM_NAME == "documents.indexing"
        assert RESULT_STREAM_NAME != STREAM_NAME
