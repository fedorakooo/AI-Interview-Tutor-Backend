from datetime import UTC, datetime

from shared_models.assessment import mocks
from shared_models.interview import InterviewContext as ContractInterviewContext
from shared_models.interview import InterviewLevel as ContractInterviewLevel
from src.domain.entities.assessment import Assessment
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.session_event import SessionEvent
from src.domain.value_objects.assessment_texts import AssessmentTexts
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.focus_text import FocusText
from src.domain.value_objects.interview_context import InterviewContext
from src.domain.value_objects.interview_template import InterviewTemplate
from src.domain.value_objects.red_flag_draft import RedFlagDraft
from src.infrastructure.mappers.assessment_mapper import AssessmentMapper
from src.infrastructure.mappers.candidate_cv_mapper import CandidateCvMapper
from src.infrastructure.mappers.interview_context_mapper import InterviewContextMapper
from src.infrastructure.mappers.interview_template_mapper import InterviewTemplateMapper
from src.infrastructure.mappers.legacy_assessment_context_mapper import LegacyAssessmentContextMapper
from src.infrastructure.mappers.session_event_mapper import SessionEventMapper

from tests.fakes import journal_mocks


def _contract_policy(cv_policy: CvPolicy):
    return mocks.CvPolicy(cv_policy.value)


def build_context(
    cv_policy: CvPolicy = CvPolicy.REQUIRED, kind: str = "legacy", cv: CandidateCv | None = None
) -> InterviewContext:
    """Build the context of a personal, corporate or legacy session."""
    if kind == "legacy":
        return LegacyAssessmentContextMapper.to_domain(mocks.mock_assessment_context(_contract_policy(cv_policy)))
    snapshot = None if cv_policy == CvPolicy.NONE else CandidateCvMapper.to_snapshot(cv or CandidateCv())
    return InterviewContextMapper.to_domain(
        ContractInterviewContext(
            session_id=mocks.mock_uid("core-session", kind, cv_policy.value),
            workspace_id=mocks.mock_uid("workspace", kind),
            template=mocks.mock_template(_contract_policy(cv_policy)),
            template_version=mocks.MOCK_TEMPLATE_VERSION,
            level=ContractInterviewLevel.MIDDLE if kind == "personal" else None,
            cv_policy=_contract_policy(cv_policy),
            cv=snapshot,
            language="en",
            start_deadline=datetime(2026, 12, 31, tzinfo=UTC),
            locale="en-GB",
        )
    )


def build_template(cv_policy: CvPolicy = CvPolicy.REQUIRED) -> InterviewTemplate:
    return InterviewTemplateMapper.to_domain(mocks.mock_template(_contract_policy(cv_policy)))


def build_events(cv_policy: CvPolicy = CvPolicy.REQUIRED) -> list[SessionEvent]:
    return [
        SessionEventMapper.to_domain(event) for event in journal_mocks.mock_session_events(_contract_policy(cv_policy))
    ]


def build_assessment(cv_policy: CvPolicy = CvPolicy.REQUIRED) -> Assessment:
    return AssessmentMapper.to_domain(journal_mocks.mock_assessment(_contract_policy(cv_policy)))


def build_texts(template: InterviewTemplate, **overrides) -> AssessmentTexts:
    flag = template.red_flags[1]
    values = {
        "overall_summary": "A solid backend candidate with gaps in async.",
        "focus": tuple(
            FocusText(
                focus_id=focus.id,
                summary_short=f"Summary of {focus.id}",
                rationale=f"Rationale of {focus.id}",
                reference_comparison="Matches the reference." if focus.id in {"databases", "async_io"} else "Ignored.",
            )
            for focus in template.criteria
        ),
        "red_flags": (
            RedFlagDraft(flag=flag, quotes=("QA handles most of that on our team",), reasoning="Delegates testing."),
        ),
    }
    return AssessmentTexts(**(values | overrides))
