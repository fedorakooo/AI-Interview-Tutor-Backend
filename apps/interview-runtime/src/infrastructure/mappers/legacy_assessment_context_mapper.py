from shared_models.assessment import AssessmentContext

from src.domain.enums.cv_policy import CvPolicy
from src.domain.value_objects.interview_context import InterviewContext
from src.infrastructure.mappers.interview_template_mapper import InterviewTemplateMapper
from src.infrastructure.mappers.legacy_reference import LegacyReference


# TEMP(step-5.12): the context of the old path as a neutral one. The candidate name is left out.
class LegacyAssessmentContextMapper:
    @staticmethod
    def to_domain(context: AssessmentContext) -> InterviewContext:
        reference = LegacyReference(
            organization_id=context.organization_id,
            vacancy_id=context.vacancy_id,
            invitation_id=context.invitation_id,
        )
        return InterviewContext(
            session_id=context.attempt_id,
            template=InterviewTemplateMapper.to_domain(context.template),
            template_version=context.template_version,
            cv_policy=CvPolicy(context.cv_policy.value),
            language=context.template.language,
            cv_reference=context.cv_correlation_id,
            source_reference=reference.model_dump(mode="json"),
        )
