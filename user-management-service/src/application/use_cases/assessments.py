from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from shared_models.assessment.contracts import (
    AssessmentCompleted,
    AssessmentContext,
    AttemptStatus,
    CvPolicy,
    EmployerNotificationRequested,
    InvitationStatus,
    VacancyStatus,
)
from shared_models.messaging.common import AnalysisStatus
from shared_models.messaging.cv_analysis import CVAnalysisJobMessage

from src.application.use_cases.data_erasure import is_erased
from src.config import settings
from src.domain.exceptions.not_found_error import NotFoundError
from src.domain.interfaces.database.uow import IUnitOfWork
from src.infrastructure.postgres.schemas.assessment_flow import (
    AssessmentCVUploadORM,
    AssessmentOutboxORM,
    AuditLogORM,
    CandidateAttemptORM,
    CandidateInvitationORM,
)


class AssessmentFlowError(Exception):
    """A deliberately non-specific public-flow failure."""


def utcnow() -> datetime:
    return datetime.now(UTC)


def invitation_is_usable(invitation) -> bool:
    if invitation.status in {InvitationStatus.REVOKED.value, InvitationStatus.EXPIRED.value}:
        return False
    return invitation.expires_at > utcnow()


class CreateInvitationUseCase:
    def __init__(self, uow: IUnitOfWork, token_handler):
        self._uow, self._tokens = uow, token_handler

    async def __call__(
        self, organization_id: UUID, vacancy_id: UUID, actor_user_id: UUID, email: str
    ) -> tuple[CandidateInvitationORM, str]:
        normalized_email = email.strip().casefold()
        async with self._uow:
            vacancy = await self._uow.vacancy_repository.get_by_id_and_organization_id(vacancy_id, organization_id)
            if vacancy is None or vacancy.status != VacancyStatus.ACTIVE or vacancy.active_template_version is None:
                raise NotFoundError("Active vacancy not found")
            template = await self._uow.vacancy_repository.get_template(vacancy_id, vacancy.active_template_version)
            if template is None:
                raise NotFoundError("Active template not found")
            token = self._tokens.generate()
            invitation = CandidateInvitationORM(
                id=uuid4(),
                organization_id=organization_id,
                vacancy_id=vacancy_id,
                template_id=template.id,
                template_version=template.version,
                token_hash=self._tokens.hash(token),
                candidate_email_normalized=normalized_email,
                expires_at=utcnow() + timedelta(hours=settings.assessment_settings.invitation_ttl_hours),
                max_attempts=1,
                attempts_started=0,
                status=InvitationStatus.CREATED.value,
                created_by=actor_user_id,
            )
            invitation = await self._uow.assessment_repository.create_invitation(invitation)
            await self._uow.assessment_repository.create_audit_entry(
                AuditLogORM(
                    id=uuid4(),
                    actor_type="user",
                    actor_id=actor_user_id,
                    action="invitation.issued",
                    organization_id=organization_id,
                    vacancy_id=vacancy_id,
                    invitation_id=invitation.id,
                    # Do not store a raw link, token, or candidate email in audit data.
                    after={"template_version": template.version, "expires_at": invitation.expires_at.isoformat()},
                )
            )
            return invitation, token


class PublicInvitationUseCase:
    def __init__(self, uow: IUnitOfWork, token_handler):
        self._uow, self._tokens = uow, token_handler

    async def preflight(self, token: str) -> CandidateInvitationORM:
        unavailable = False
        async with self._uow:
            invitation = await self._uow.assessment_repository.get_invitation_by_hash_for_update(
                self._tokens.hash(token)
            )
            if invitation is None or invitation.status in {
                InvitationStatus.REVOKED.value,
                InvitationStatus.COMPLETED.value,
            }:
                unavailable = True
            elif invitation.expires_at <= utcnow():
                invitation.status = InvitationStatus.EXPIRED.value
                unavailable = True
            elif invitation.status == InvitationStatus.CREATED.value:
                invitation.status = InvitationStatus.OPENED.value
                await self._uow.assessment_repository.create_audit_entry(
                    AuditLogORM(
                        id=uuid4(),
                        actor_type="candidate",
                        actor_id=None,
                        action="invitation.opened",
                        organization_id=invitation.organization_id,
                        vacancy_id=invitation.vacancy_id,
                        invitation_id=invitation.id,
                    )
                )
        if unavailable or invitation is None:
            raise AssessmentFlowError()
        return invitation

    async def start(
        self, token: str, email: str, display_name: str | None, consent_version: str
    ) -> CandidateAttemptORM:
        normalized_email = email.strip().casefold()
        unavailable = False
        async with self._uow:
            invitation = await self._uow.assessment_repository.get_invitation_by_hash_for_update(
                self._tokens.hash(token)
            )
            if (
                invitation is None
                or invitation.expires_at <= utcnow()
                or invitation.status
                in {
                    InvitationStatus.REVOKED.value,
                    InvitationStatus.COMPLETED.value,
                    InvitationStatus.EXPIRED.value,
                }
                or invitation.candidate_email_normalized != normalized_email
            ):
                if invitation is not None and invitation.expires_at <= utcnow():
                    invitation.status = InvitationStatus.EXPIRED.value
                unavailable = True
            else:
                existing = await self._uow.assessment_repository.get_attempt_for_invitation(invitation.id)
                if existing is not None:
                    return existing
                if invitation.attempts_started >= invitation.max_attempts:
                    unavailable = True
                else:
                    invitation.attempts_started += 1
                    invitation.status = InvitationStatus.IN_PROGRESS.value
                    attempt = CandidateAttemptORM(
                        id=uuid4(),
                        invitation_id=invitation.id,
                        candidate_email_normalized=normalized_email,
                        candidate_display_name=(display_name or "").strip() or None,
                        consent_version=consent_version,
                        consented_at=utcnow(),
                        status=AttemptStatus.CREATED.value,
                        started_at=utcnow(),
                    )
                    template = await self._uow.vacancy_repository.get_template(
                        invitation.vacancy_id, invitation.template_version
                    )
                    if template is not None and template.snapshot.cv_policy == CvPolicy.NONE:
                        attempt.status = AttemptStatus.READY.value
                    attempt = await self._uow.assessment_repository.create_attempt(attempt)
                    await self._uow.assessment_repository.create_audit_entry(
                        AuditLogORM(
                            id=uuid4(),
                            actor_type="candidate",
                            actor_id=None,
                            action="invitation.started",
                            organization_id=invitation.organization_id,
                            vacancy_id=invitation.vacancy_id,
                            invitation_id=invitation.id,
                            attempt_id=attempt.id,
                            after={"consent_version": consent_version},
                        )
                    )
        if unavailable:
            raise AssessmentFlowError()
        return attempt


class RevokeInvitationUseCase:
    def __init__(self, uow: IUnitOfWork):
        self._uow = uow

    async def __call__(self, organization_id: UUID, invitation_id: UUID, actor_user_id: UUID) -> CandidateInvitationORM:
        async with self._uow:
            invitation = await self._uow.assessment_repository.get_invitation(organization_id, invitation_id)
            if invitation is None:
                raise NotFoundError("Invitation not found")
            if invitation.status not in {InvitationStatus.COMPLETED.value, InvitationStatus.EXPIRED.value}:
                invitation.status, invitation.revoked_at, invitation.revoked_by = (
                    InvitationStatus.REVOKED.value,
                    utcnow(),
                    actor_user_id,
                )
                await self._uow.assessment_repository.create_audit_entry(
                    AuditLogORM(
                        id=uuid4(),
                        actor_type="user",
                        actor_id=actor_user_id,
                        action="invitation.revoked",
                        organization_id=organization_id,
                        vacancy_id=invitation.vacancy_id,
                        invitation_id=invitation.id,
                    )
                )
            return invitation


async def _cv_policy_for_attempt(uow: IUnitOfWork, attempt_id: UUID) -> CvPolicy:
    row = await uow.assessment_repository.get_attempt_with_invitation(attempt_id)
    if row is None:
        raise AssessmentFlowError()
    _, invitation = row
    template = await uow.vacancy_repository.get_template(invitation.vacancy_id, invitation.template_version)
    if template is None:
        raise AssessmentFlowError()
    return template.snapshot.cv_policy


class SkipAttemptCVUseCase:
    """Let a candidate skip an optional CV so the attempt becomes ready."""

    def __init__(self, uow: IUnitOfWork):
        self._uow = uow

    async def __call__(self, attempt_id: UUID) -> CandidateAttemptORM:
        async with self._uow:
            attempt = await self._uow.assessment_repository.get_attempt(attempt_id)
            if attempt is None or await _cv_policy_for_attempt(self._uow, attempt_id) != CvPolicy.OPTIONAL:
                raise AssessmentFlowError()
            if attempt.status == AttemptStatus.READY.value and attempt.cv_correlation_id is None:
                return attempt
            if attempt.status != AttemptStatus.CREATED.value:
                raise AssessmentFlowError()
            attempt.status = AttemptStatus.READY.value
            return attempt


class EnsureInterviewAccessUseCase:
    """Check that an attempt may start or resume its interview."""

    def __init__(self, uow: IUnitOfWork):
        self._uow = uow

    async def __call__(self, attempt_id: UUID) -> None:
        async with self._uow:
            row = await self._uow.assessment_repository.get_attempt_with_invitation(attempt_id)
            if row is None:
                raise NotFoundError("Assessment attempt not found")
            attempt, invitation = row
            ready = attempt.status in {AttemptStatus.READY.value, AttemptStatus.IN_PROGRESS.value}
            if not ready or not invitation_is_usable(invitation):
                raise AssessmentFlowError()


class UploadAttemptCVUseCase:
    """Persist and enqueue an anonymous candidate CV under its attempt boundary."""

    def __init__(self, uow: IUnitOfWork, s3_client, producer):
        self._uow, self._s3, self._producer = uow, s3_client, producer

    async def __call__(
        self, attempt_id: UUID, file_bytes: bytes, filename: str, content_type: str
    ) -> AssessmentCVUploadORM:
        # Reuse the same strict validation as the authenticated CV endpoint.
        from src.application.use_cases.cv.upload_cv_use_case import UploadCVUseCase

        # Keeping one canonical validator prevents the public path from
        # drifting from authenticated CV validation.
        UploadCVUseCase.validate_upload(file_bytes, content_type)
        async with self._uow:
            attempt = await self._uow.assessment_repository.get_attempt(attempt_id)
            if attempt is None:
                raise AssessmentFlowError()
            if await _cv_policy_for_attempt(self._uow, attempt_id) == CvPolicy.NONE:
                raise AssessmentFlowError()
            existing = await self._uow.assessment_repository.get_cv_upload_for_attempt(attempt_id)
            if existing is not None:
                return existing
            correlation_id = uuid4()
            key = f"assessment-cvs/{attempt_id}/{correlation_id}.pdf"
            try:
                await self._s3.put_object(key=key, body=file_bytes, content_type=content_type)
            except Exception as exc:
                raise AssessmentFlowError() from exc
            upload = await self._uow.assessment_repository.create_cv_upload(
                AssessmentCVUploadORM(
                    id=uuid4(),
                    attempt_id=attempt_id,
                    correlation_id=correlation_id,
                    s3_object_key=key,
                    original_filename=filename or None,
                    status=AnalysisStatus.PENDING.value,
                )
            )
            attempt.cv_correlation_id = correlation_id
            attempt.status = AttemptStatus.CV_PROCESSING.value
        try:
            await self._producer.send_message(
                CVAnalysisJobMessage(
                    correlation_id=upload.correlation_id,
                    user_id=attempt_id,
                    s3_object_key=upload.s3_object_key,
                    original_filename=upload.original_filename,
                    published_at=datetime.now(UTC),
                ).model_dump_json()
            )
        except Exception as exc:
            async with self._uow:
                upload.status, upload.error_code = AnalysisStatus.FAILED.value, "PUBLISH_FAILED"
                attempt = await self._uow.assessment_repository.get_attempt(attempt_id)
                if attempt:
                    attempt.status, attempt.failure_code = AttemptStatus.FAILED.value, "PUBLISH_FAILED"
            raise AssessmentFlowError() from exc
        return upload


class GetAssessmentContextUseCase:
    """Build the server-owned assessment context for Interview Service.

    Browser data is never accepted as a source of vacancy/template context.
    """

    def __init__(self, uow: IUnitOfWork):
        self._uow = uow

    async def __call__(self, attempt_id: UUID) -> AssessmentContext:
        async with self._uow:
            row = await self._uow.assessment_repository.get_attempt_with_invitation(attempt_id)
            if row is None:
                raise NotFoundError("Assessment attempt not found")
            attempt, invitation = row
            if attempt.status not in {
                AttemptStatus.READY.value,
                AttemptStatus.IN_PROGRESS.value,
                AttemptStatus.COMPLETED.value,
            }:
                raise AssessmentFlowError()
            vacancy = await self._uow.vacancy_repository.get_by_id_and_organization_id(
                invitation.vacancy_id, invitation.organization_id
            )
            template = await self._uow.vacancy_repository.get_template(
                invitation.vacancy_id, invitation.template_version
            )
            if vacancy is None or template is None:
                raise AssessmentFlowError()
            if attempt.status != AttemptStatus.COMPLETED.value and (
                vacancy.status != VacancyStatus.ACTIVE or not invitation_is_usable(invitation)
            ):
                raise AssessmentFlowError()
            if template.snapshot.cv_policy == CvPolicy.REQUIRED and attempt.cv_correlation_id is None:
                raise AssessmentFlowError()
            return AssessmentContext(
                attempt_id=attempt.id,
                organization_id=invitation.organization_id,
                vacancy_id=invitation.vacancy_id,
                invitation_id=invitation.id,
                template_version=invitation.template_version,
                template=template.snapshot,
                cv_correlation_id=attempt.cv_correlation_id,
                candidate_display_name=attempt.candidate_display_name,
                job_description=vacancy.job_description or None,
                brief=template.snapshot.brief or None,
            )


class RegisterAssessmentCompletionUseCase:
    """Register only a trusted Interview Service completion event exactly once."""

    consumer_name = "user-management.assessment-completed.v1"

    def __init__(self, uow: IUnitOfWork):
        self._uow = uow

    async def __call__(self, event: AssessmentCompleted) -> CandidateAttemptORM | None:
        async with self._uow:
            if not await self._uow.assessment_repository.claim_event(self.consumer_name, event.event_id):
                return None
            row = await self._uow.assessment_repository.get_attempt_with_invitation(event.attempt_id)
            if row is None:
                raise AssessmentFlowError()
            attempt, invitation = row
            if (
                invitation.id != event.invitation_id
                or invitation.organization_id != event.organization_id
                or invitation.vacancy_id != event.vacancy_id
            ):
                raise AssessmentFlowError()
            if attempt.status == AttemptStatus.COMPLETED.value:
                if is_erased(attempt.candidate_email_normalized):
                    return attempt
                if (
                    attempt.interview_session_id != event.session_id
                    or attempt.report_reference != event.report_reference
                ):
                    raise AssessmentFlowError()
                return attempt
            if attempt.status not in {AttemptStatus.READY.value, AttemptStatus.IN_PROGRESS.value}:
                raise AssessmentFlowError()
            attempt.status = AttemptStatus.COMPLETED.value
            attempt.completed_at = utcnow()
            attempt.interview_session_id = event.session_id
            attempt.report_reference = event.report_reference
            attempt.report_version = event.report_version
            invitation.status = InvitationStatus.COMPLETED.value
            notification = EmployerNotificationRequested(
                event_id=uuid4(),
                occurred_at=utcnow(),
                correlation_id=event.correlation_id,
                organization_id=invitation.organization_id,
                vacancy_id=invitation.vacancy_id,
                invitation_id=invitation.id,
                attempt_id=attempt.id,
                report_version=event.report_version,
            )
            # This row is committed with the report reference.  A dispatcher
            # publishes it later, so a broker outage cannot lose the request.
            await self._uow.assessment_repository.create_outbox_message(
                AssessmentOutboxORM(
                    id=uuid4(),
                    event_id=notification.event_id,
                    event_type="employer_notification_requested.v1",
                    payload=notification.model_dump(mode="json"),
                )
            )
            await self._uow.assessment_repository.create_audit_entry(
                AuditLogORM(
                    id=uuid4(),
                    actor_type="service",
                    actor_id=None,
                    action="assessment.completed",
                    organization_id=invitation.organization_id,
                    vacancy_id=invitation.vacancy_id,
                    invitation_id=invitation.id,
                    attempt_id=attempt.id,
                    after={
                        "session_id": event.session_id,
                        "report_version": event.report_version,
                        "event_id": str(event.event_id),
                    },
                )
            )
            return attempt
