from shared_models.assessment import AssessmentCompleted as ContractAssessmentCompleted

from src.domain.events.assessment_completed import AssessmentCompleted
from src.infrastructure.mappers.legacy_reference import LegacyReference


class AssessmentCompletedMapper:
    @staticmethod
    def to_contract(event: AssessmentCompleted) -> ContractAssessmentCompleted:
        reference = LegacyReference.model_validate(event.source_reference)
        return ContractAssessmentCompleted(
            event_id=event.event_id,
            occurred_at=event.occurred_at,
            correlation_id=event.correlation_id,
            organization_id=reference.organization_id,
            vacancy_id=reference.vacancy_id,
            invitation_id=reference.invitation_id,
            attempt_id=event.session_id,
            session_id=str(event.session_id),
            report_reference=event.report_reference,
            report_version=event.report_version,
        )

    @staticmethod
    def to_domain(event: ContractAssessmentCompleted) -> AssessmentCompleted:
        reference = LegacyReference(
            organization_id=event.organization_id, vacancy_id=event.vacancy_id, invitation_id=event.invitation_id
        )
        return AssessmentCompleted(
            event_id=event.event_id,
            occurred_at=event.occurred_at,
            correlation_id=event.correlation_id,
            session_id=event.attempt_id,
            source_reference=reference.model_dump(mode="json"),
            report_reference=event.report_reference,
            report_version=event.report_version,
        )
