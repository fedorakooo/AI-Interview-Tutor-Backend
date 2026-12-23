import pytest
from pydantic import ValidationError
from shared_models.assessment import CvPolicy
from src.infrastructure.documents.evidence_document import QuoteDocument
from src.infrastructure.documents.session_event_document import (
    SessionCompletedDocument,
    SessionEventAdapter,
    SessionStartedDocument,
)

from tests.fakes import journal_mocks

POLICIES = [CvPolicy.REQUIRED, CvPolicy.NONE]


@pytest.mark.parametrize("policy", POLICIES)
def test_event_documents_round_trip_through_the_discriminated_union(policy: CvPolicy) -> None:
    events = journal_mocks.mock_session_events(policy)

    restored = [SessionEventAdapter.validate_json(SessionEventAdapter.dump_json(event)) for event in events]

    assert restored == events
    assert isinstance(restored[0], SessionStartedDocument)
    assert isinstance(restored[-1], SessionCompletedDocument)


def test_quote_document_rejects_an_inconsistent_span() -> None:
    with pytest.raises(ValidationError):
        QuoteDocument(event_seq=1, start=0, end=5, text="abc")
