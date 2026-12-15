from abc import ABC, abstractmethod
from uuid import UUID

from src.infrastructure.postgres.schemas.assessment_flow import (
    AssessmentCVUploadORM,
    AssessmentOutboxORM,
    AuditLogORM,
    CandidateAttemptORM,
    CandidateInvitationORM,
    HumanDecisionHistoryORM,
    HumanDecisionORM,
)


class IAssessmentRepository(ABC):
    @abstractmethod
    async def create_invitation(self, invitation: CandidateInvitationORM) -> CandidateInvitationORM: ...

    @abstractmethod
    async def list_invitations(self, organization_id: UUID, vacancy_id: UUID) -> list[CandidateInvitationORM]: ...

    @abstractmethod
    async def get_invitation(self, organization_id: UUID, invitation_id: UUID) -> CandidateInvitationORM | None: ...

    @abstractmethod
    async def get_invitation_by_hash_for_update(self, token_hash: str) -> CandidateInvitationORM | None: ...

    @abstractmethod
    async def create_attempt(self, attempt: CandidateAttemptORM) -> CandidateAttemptORM: ...

    @abstractmethod
    async def get_attempt_for_invitation(self, invitation_id: UUID) -> CandidateAttemptORM | None: ...

    @abstractmethod
    async def get_attempt(self, attempt_id: UUID) -> CandidateAttemptORM | None: ...

    @abstractmethod
    async def get_attempt_with_invitation(
        self, attempt_id: UUID
    ) -> tuple[CandidateAttemptORM, CandidateInvitationORM] | None: ...

    @abstractmethod
    async def claim_event(self, consumer_name: str, event_id: UUID) -> bool: ...

    @abstractmethod
    async def create_outbox_message(self, message: AssessmentOutboxORM) -> AssessmentOutboxORM: ...

    @abstractmethod
    async def has_outbox_message(self, event_type: str, event_id: UUID) -> bool: ...

    @abstractmethod
    async def claim_outbox_messages(self, limit: int) -> list[AssessmentOutboxORM]: ...

    @abstractmethod
    async def mark_outbox_published(self, message_id: UUID) -> None: ...

    @abstractmethod
    async def release_outbox_message(self, message_id: UUID, error: str) -> None: ...

    @abstractmethod
    async def create_cv_upload(self, upload: AssessmentCVUploadORM) -> AssessmentCVUploadORM: ...

    @abstractmethod
    async def get_cv_upload_for_attempt(self, attempt_id: UUID) -> AssessmentCVUploadORM | None: ...

    @abstractmethod
    async def get_cv_upload_by_correlation_id(self, correlation_id: UUID) -> AssessmentCVUploadORM | None: ...

    @abstractmethod
    async def get_attempt_for_organization(
        self, organization_id: UUID, attempt_id: UUID
    ) -> CandidateAttemptORM | None: ...

    @abstractmethod
    async def list_attempts_for_vacancy(
        self, organization_id: UUID, vacancy_id: UUID, limit: int, offset: int
    ) -> list[CandidateAttemptORM]: ...

    @abstractmethod
    async def get_decision(self, attempt_id: UUID) -> HumanDecisionORM | None: ...

    @abstractmethod
    async def upsert_decision(
        self, attempt_id: UUID, decision: str, private_note: str | None, actor_user_id: UUID
    ) -> HumanDecisionORM: ...

    @abstractmethod
    async def list_decision_history(self, attempt_id: UUID) -> list[HumanDecisionHistoryORM]: ...

    @abstractmethod
    async def list_attempts_due_for_erasure(
        self, limit: int
    ) -> list[tuple[CandidateAttemptORM, CandidateInvitationORM]]: ...

    @abstractmethod
    async def list_invitations_due_for_erasure(self, limit: int) -> list[CandidateInvitationORM]: ...

    @abstractmethod
    async def clear_decision_notes(self, attempt_id: UUID) -> None: ...

    @abstractmethod
    async def create_audit_entry(self, entry: AuditLogORM) -> AuditLogORM: ...
