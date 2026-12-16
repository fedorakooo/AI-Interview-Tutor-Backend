from shared_models.assessment.contracts import AttemptStatus
from shared_models.messaging import AnalysisStatus, CvAnalysisCompleted, CvAnalysisFailed
from src.application.use_cases.data_erasure import ERASED_OBJECT_KEY
from src.domain.interfaces.database.uow import IUnitOfWork


class RegisterCvResultUseCase:
    """TEMP(step-5.12): move an attempt of the hiring flow on when its CV is analyzed. Platform Core keeps the data."""

    def __init__(self, uow: IUnitOfWork):
        self._uow = uow

    async def __call__(self, event: CvAnalysisCompleted | CvAnalysisFailed) -> bool:
        """Return False for a CV of a user, which belongs to Platform Core, and for a late or repeated result."""
        async with self._uow:
            repository = self._uow.assessment_repository
            upload = await repository.get_cv_upload_by_correlation_id(event.payload.correlation_id)
            if upload is None or upload.s3_object_key == ERASED_OBJECT_KEY:
                return False
            if upload.status == AnalysisStatus.COMPLETED.value:
                return False
            attempt = await repository.get_attempt(upload.attempt_id)
            # The candidate can go on without a CV after a failure, and a late result must not change that attempt.
            if isinstance(event, CvAnalysisCompleted):
                upload.status, upload.error_code, upload.error_message = AnalysisStatus.COMPLETED.value, None, None
                if attempt is not None and attempt.status in (AttemptStatus.CV_PROCESSING, AttemptStatus.FAILED):
                    attempt.status, attempt.failure_code = AttemptStatus.READY.value, None
            else:
                upload.status, upload.error_code = AnalysisStatus.FAILED.value, event.payload.error_code
                if attempt is not None and attempt.status == AttemptStatus.CV_PROCESSING:
                    attempt.status, attempt.failure_code = AttemptStatus.FAILED.value, event.payload.error_code
            return True
