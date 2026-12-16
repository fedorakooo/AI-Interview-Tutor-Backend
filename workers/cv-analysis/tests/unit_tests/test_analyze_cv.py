import logging

import pytest
from shared_models.messaging import CvAnalysisCompleted, CvAnalysisFailed, CVAnalysisJobMessage
from src.application.analyze_cv import AnalyzeCV
from src.domain.errors import (
    CVAnalysisError,
    ExtractionFailedError,
    FileMissingError,
    InvalidPDFError,
    LLMParseError,
    LLMRateLimitError,
    S3DownloadError,
    TransientAnalysisError,
)

from tests.fakes import CV, FakeAnalyzer, FakePublisher, FakeReader, FakeStorage

MAX_BYTES = 100


def use_case(
    publisher: FakePublisher,
    storage: FakeStorage | None = None,
    reader: FakeReader | None = None,
    analyzer: FakeAnalyzer | None = None,
) -> AnalyzeCV:
    return AnalyzeCV(storage or FakeStorage(), reader or FakeReader(), analyzer or FakeAnalyzer(), publisher, MAX_BYTES)


@pytest.mark.parametrize("text", ["x" * 250, "abc", "Contact: robin@example.com"])
async def test_publishes_the_cv_data(job: CVAnalysisJobMessage, text: str) -> None:
    publisher, analyzer = FakePublisher(), FakeAnalyzer()

    await use_case(publisher, reader=FakeReader(text), analyzer=analyzer)(job, is_last_attempt=False)

    (event,) = publisher.events
    assert isinstance(event, CvAnalysisCompleted)
    assert event.correlation_id == event.payload.correlation_id == job.correlation_id
    assert event.payload.cv == CV
    assert (event.payload.extraction_metadata.page_count, event.payload.extraction_metadata.char_count) == (
        2,
        len(text),
    )
    assert analyzer.calls == [(text, str(job.correlation_id))]


async def test_text_that_postgresql_cannot_store_is_cleaned(job: CVAnalysisJobMessage) -> None:
    analyzer = FakeAnalyzer()
    await use_case(FakePublisher(), reader=FakeReader("Py\x00thon"), analyzer=analyzer)(job, is_last_attempt=False)
    assert analyzer.calls[0][0] == "Python"


@pytest.mark.parametrize(
    ("storage", "reader", "code"),
    [
        (FakeStorage(b""), FakeReader(), "FILE_EMPTY"),
        (FakeStorage(b"%PDF-" + b"x" * MAX_BYTES), FakeReader(), "FILE_TOO_LARGE"),
        (FakeStorage(b"MZ"), FakeReader(), "INVALID_PDF"),
        (FakeStorage(), FakeReader(InvalidPDFError("damaged")), "INVALID_PDF"),
        (FakeStorage(), FakeReader(" \n\x00\t "), "EXTRACTION_EMPTY"),
        (FakeStorage(FileMissingError("deleted")), FakeReader(), "FILE_NOT_FOUND"),
    ],
)
async def test_a_failure_that_cannot_be_repeated_is_published_at_once(
    job: CVAnalysisJobMessage, storage: FakeStorage, reader: FakeReader, code: str
) -> None:
    publisher, analyzer = FakePublisher(), FakeAnalyzer()

    await use_case(publisher, storage, reader, analyzer)(job, is_last_attempt=False)

    (event,) = publisher.events
    assert isinstance(event, CvAnalysisFailed)
    assert (event.payload.correlation_id, event.payload.error_code) == (job.correlation_id, code)
    assert analyzer.calls == []


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (S3DownloadError("down"), "S3_DOWNLOAD_FAILED"),
        (ExtractionFailedError("failed"), "EXTRACTION_FAILED"),
        (LLMParseError("no data"), "LLM_PARSE_ERROR"),
        (LLMRateLimitError("limit"), "LLM_RATE_LIMIT"),
        (TransientAnalysisError("down"), "TRANSIENT_ERROR"),
        (RuntimeError("unexpected"), "CV_ANALYSIS_ERROR"),
    ],
)
async def test_a_temporary_failure_is_published_only_after_the_last_attempt(
    job: CVAnalysisJobMessage, error: Exception, code: str
) -> None:
    publisher = FakePublisher()

    with pytest.raises(type(error)):
        await use_case(publisher, analyzer=FakeAnalyzer(error))(job, is_last_attempt=False)
    assert publisher.events == []

    with pytest.raises(type(error)):
        await use_case(publisher, analyzer=FakeAnalyzer(error))(job, is_last_attempt=True)
    assert [event.payload.error_code for event in publisher.events] == [code]


async def test_a_broker_failure_is_not_reported_as_a_failure_of_the_analysis(job: CVAnalysisJobMessage) -> None:
    with pytest.raises(ConnectionError):
        await use_case(FakePublisher(ConnectionError("down")))(job, is_last_attempt=True)


async def test_logs_have_no_cv_content(job: CVAnalysisJobMessage, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        await use_case(FakePublisher())(job, is_last_attempt=False)
        with pytest.raises(CVAnalysisError):
            await use_case(FakePublisher(), analyzer=FakeAnalyzer(LLMParseError("x")))(job, is_last_attempt=True)
    assert str(job.correlation_id) in caplog.text
    assert "Secret" not in caplog.text and job.s3_object_key not in caplog.text
