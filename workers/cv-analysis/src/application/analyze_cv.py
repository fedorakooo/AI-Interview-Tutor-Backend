import asyncio
import logging
import time

from shared_models.messaging import (
    CvAnalysisCompleted,
    CvAnalysisCompletedPayload,
    CvAnalysisFailed,
    CvAnalysisFailedPayload,
    CVAnalysisJobMessage,
    ExtractionMetadata,
)

from src.application.interfaces import ICVAnalyzer, IFileStorage, IPdfReader, IResultPublisher
from src.domain.errors import CVAnalysisError, EmptyExtractionError
from src.domain.pdf import validate_pdf

logger = logging.getLogger(__name__)


class AnalyzeCV:
    """Turns an uploaded PDF into an event with the CV data or with the code of the failure."""

    def __init__(
        self,
        storage: IFileStorage,
        reader: IPdfReader,
        analyzer: ICVAnalyzer,
        publisher: IResultPublisher,
        max_file_bytes: int,
    ) -> None:
        self._storage = storage
        self._reader = reader
        self._analyzer = analyzer
        self._publisher = publisher
        self._max_file_bytes = max_file_bytes

    async def __call__(self, job: CVAnalysisJobMessage, *, is_last_attempt: bool) -> None:
        """Raises the error when the job can be repeated. The failure is published only when it is final."""
        try:
            payload = await self._analyze(job)
        except Exception as error:
            is_final = isinstance(error, CVAnalysisError) and not error.retryable
            if is_final or is_last_attempt:
                await self._publish_failure(job, error)
            if is_final:
                return
            raise
        # Outside of the try block: a broker failure is not a failure of the analysis.
        await self._publisher.publish(CvAnalysisCompleted(correlation_id=job.correlation_id, payload=payload))
        logger.info("CV analysis completed correlation_id=%s", job.correlation_id)

    async def _analyze(self, job: CVAnalysisJobMessage) -> CvAnalysisCompletedPayload:
        started_at = time.monotonic()
        data = await self._storage.read(job.s3_object_key)
        validate_pdf(data, self._max_file_bytes)
        pdf = await asyncio.to_thread(self._reader.read, data)
        # PostgreSQL cannot store this character.
        text = pdf.text.replace("\x00", "")
        if not text.strip():
            raise EmptyExtractionError("The PDF has no text")
        cv = await self._analyzer.analyze(text, operation_id=str(job.correlation_id))
        metadata = ExtractionMetadata(
            method=pdf.method,
            page_count=pdf.page_count,
            char_count=len(text),
            duration_ms=int((time.monotonic() - started_at) * 1000),
            warnings=list(pdf.warnings),
        )
        return CvAnalysisCompletedPayload(correlation_id=job.correlation_id, cv=cv, extraction_metadata=metadata)

    async def _publish_failure(self, job: CVAnalysisJobMessage, error: Exception) -> None:
        code = error.code if isinstance(error, CVAnalysisError) else CVAnalysisError.code
        payload = CvAnalysisFailedPayload(correlation_id=job.correlation_id, error_code=code)
        await self._publisher.publish(CvAnalysisFailed(correlation_id=job.correlation_id, payload=payload))
        logger.warning("CV analysis failed correlation_id=%s code=%s", job.correlation_id, code)
