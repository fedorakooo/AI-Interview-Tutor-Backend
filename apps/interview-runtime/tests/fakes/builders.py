from datetime import UTC, datetime

from shared_models.assessment import CvPolicy as ContractCvPolicy
from shared_models.interview import InterviewContext as ContractInterviewContext
from shared_models.interview import InterviewLevel as ContractInterviewLevel
from src.domain.enums.cv_policy import CvPolicy
from src.domain.events.session_event import SessionEvent
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.interview_context import InterviewContext
from src.domain.value_objects.interview_template import InterviewTemplate
from src.infrastructure.mappers.candidate_cv_mapper import CandidateCvMapper
from src.infrastructure.mappers.interview_context_mapper import InterviewContextMapper
from src.infrastructure.mappers.interview_template_mapper import InterviewTemplateMapper
from src.infrastructure.mappers.session_event_mapper import SessionEventMapper

from tests.fakes import journal_mocks
from tests.fakes.template import MOCK_TEMPLATE_VERSION, mock_template, mock_uid


def _contract_policy(cv_policy: CvPolicy) -> ContractCvPolicy:
    return ContractCvPolicy(cv_policy.value)


def build_context(
    cv_policy: CvPolicy = CvPolicy.REQUIRED, kind: str = "personal", cv: CandidateCv | None = None
) -> InterviewContext:
    """Build the context of a personal or corporate session."""
    snapshot = None if cv_policy == CvPolicy.NONE else CandidateCvMapper.to_snapshot(cv or CandidateCv())
    return InterviewContextMapper.to_domain(
        ContractInterviewContext(
            session_id=mock_uid("core-session", kind, cv_policy.value),
            workspace_id=mock_uid("workspace", kind),
            template=mock_template(_contract_policy(cv_policy)),
            template_version=MOCK_TEMPLATE_VERSION,
            level=ContractInterviewLevel.MIDDLE if kind == "personal" else None,
            cv_policy=_contract_policy(cv_policy),
            cv=snapshot,
            language="en",
            start_deadline=datetime(2026, 12, 31, tzinfo=UTC),
            locale="en-GB",
        )
    )


def build_template(cv_policy: CvPolicy = CvPolicy.REQUIRED) -> InterviewTemplate:
    return InterviewTemplateMapper.to_domain(mock_template(_contract_policy(cv_policy)))


def build_events(cv_policy: CvPolicy = CvPolicy.REQUIRED) -> list[SessionEvent]:
    return [
        SessionEventMapper.to_domain(event) for event in journal_mocks.mock_session_events(_contract_policy(cv_policy))
    ]
