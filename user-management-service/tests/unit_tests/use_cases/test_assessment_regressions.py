"""Cover recruitment assessment use cases."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from shared_models.assessment.contracts import CvPolicy, HumanDecisionType
from src.application.use_cases.assessments import (
    AssessmentFlowError,
    CreateInvitationUseCase,
    GetAssessmentContextUseCase,
    PublicInvitationUseCase,
    RegisterAssessmentCompletionUseCase,
    RevokeInvitationUseCase,
    UploadAttemptCVUseCase,
)
from src.application.use_cases.employer_assessment import (
    GetAuthorizedReportUseCase,
    ListCandidatesUseCase,
    ListHumanDecisionHistoryUseCase,
    RecordHumanDecisionUseCase,
)
from src.domain.exceptions.not_found_error import NotFoundError

from tests.unit_tests.use_cases.test_assessment_completion_use_cases import (
    _AssessmentRepository,
    _event,
    _state,
    _VacancyRepository,
)
from tests.unit_tests.use_cases.test_assessment_completion_use_cases import (
    _Uow as CompletionUow,
)
from tests.unit_tests.use_cases.test_public_invitation_audit import (
    _invitation,
    _Repository,
    _Tokens,
    _Uow,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [None, "revoked", "completed"])
async def test_preflight_rejects_unavailable_invitation(status):
    invitation = _invitation() if status else None
    if invitation:
        invitation.status = status
    repository = _Repository(invitation)
    with pytest.raises(AssessmentFlowError):
        await PublicInvitationUseCase(_Uow(repository), _Tokens()).preflight("token")
    assert repository.audit_entries == []


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["missing", "expired", "revoked", "completed", "expired_status", "email", "limit"])
async def test_start_rejects_unavailable_invitation(reason):
    invitation = _invitation()
    if reason == "expired":
        invitation.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    if reason in {"revoked", "completed", "expired_status"}:
        invitation.status = "expired" if reason == "expired_status" else reason
    if reason == "limit":
        invitation.attempts_started = 1
    repository = _Repository(None if reason == "missing" else invitation)
    email = "other@example.com" if reason == "email" else "candidate@example.com"
    with pytest.raises(AssessmentFlowError):
        await PublicInvitationUseCase(_Uow(repository), _Tokens()).start("token", email, None, "privacy-v1")
    assert repository.attempt is None
    assert repository.audit_entries == []
    if reason == "expired":
        assert invitation.status == "expired"


@pytest.mark.asyncio
async def test_start_normalizes_identity_and_empty_display_name():
    repository = _Repository(_invitation())
    attempt = await PublicInvitationUseCase(_Uow(repository), _Tokens()).start(
        "token",
        "  CANDIDATE@EXAMPLE.COM  ",
        "   ",
        "privacy-v1",
    )
    assert attempt.candidate_email_normalized == "candidate@example.com"
    assert attempt.candidate_display_name is None
    assert attempt.consented_at is not None
    assert repository.audit_entries[0].after == {"consent_version": "privacy-v1"}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["ok", "missing", "inactive", "no_version", "no_template"])
async def test_create_invitation_requires_active_fixed_template(case):
    organization_id, vacancy_id, actor_id, template_id = (uuid4() for _ in range(4))
    vacancy = SimpleNamespace(status="active", active_template_version=3)
    if case == "inactive":
        vacancy.status = "draft"
    if case == "no_version":
        vacancy.active_template_version = None
    repository = SimpleNamespace(create_invitation=AsyncMock(side_effect=lambda x: x), create_audit_entry=AsyncMock())
    vacancies = SimpleNamespace(
        get_by_id_and_organization_id=AsyncMock(return_value=None if case == "missing" else vacancy),
        get_template=AsyncMock(
            return_value=None if case == "no_template" else SimpleNamespace(id=template_id, version=3)
        ),
    )
    uow = CompletionUow(repository, vacancies)
    tokens = SimpleNamespace(generate=lambda: "test-token", hash=lambda token: "digest:" + token)
    use_case = CreateInvitationUseCase(uow, tokens)
    if case != "ok":
        with pytest.raises(NotFoundError):
            await use_case(organization_id, vacancy_id, actor_id, " Candidate@Example.com ")
        repository.create_invitation.assert_not_awaited()
        return
    invitation, token = await use_case(organization_id, vacancy_id, actor_id, " Candidate@Example.com ")
    assert token == "test-token"
    assert invitation.token_hash == "digest:test-token"
    assert invitation.template_id == template_id and invitation.template_version == 3
    assert invitation.candidate_email_normalized == "candidate@example.com"
    assert invitation.expires_at > datetime.now(UTC)
    audit = repository.create_audit_entry.call_args.args[0]
    assert set(audit.after) == {"template_version", "expires_at"}


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [None, "created", "completed", "expired"])
async def test_revoke_invitation_preserves_terminal_states(status):
    invitation = SimpleNamespace(id=uuid4(), status=status, vacancy_id=uuid4()) if status else None
    repository = SimpleNamespace(get_invitation=AsyncMock(return_value=invitation), create_audit_entry=AsyncMock())
    use_case = RevokeInvitationUseCase(CompletionUow(repository))
    organization_id, invitation_id, actor_id = (uuid4() for _ in range(3))
    if invitation is None:
        with pytest.raises(NotFoundError):
            await use_case(organization_id, invitation_id, actor_id)
        return
    result = await use_case(organization_id, invitation_id, actor_id)
    assert result is invitation
    if status == "created":
        assert result.status == "revoked" and result.revoked_by == actor_id
        assert result.revoked_at is not None
        repository.create_audit_entry.assert_awaited_once()
    else:
        assert result.status == status
        repository.create_audit_entry.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["ok", "missing", "existing", "storage_error", "publish_error", "publish_error_missing"]
)
async def test_upload_attempt_cv_preserves_attempt_boundary(case):
    attempt_id = uuid4()
    attempt = SimpleNamespace(status="created", cv_correlation_id=None)
    existing = SimpleNamespace(id=uuid4())
    repository = SimpleNamespace(
        get_attempt=AsyncMock(return_value=None if case == "missing" else attempt),
        get_attempt_with_invitation=AsyncMock(
            return_value=(attempt, SimpleNamespace(vacancy_id=uuid4(), template_version=1))
        ),
        get_cv_upload_for_attempt=AsyncMock(return_value=existing if case == "existing" else None),
        create_cv_upload=AsyncMock(side_effect=lambda x: x),
    )
    if case == "publish_error_missing":
        repository.get_attempt = AsyncMock(side_effect=[attempt, None])
    storage = SimpleNamespace(
        put_object=AsyncMock(side_effect=OSError("unavailable") if case == "storage_error" else None)
    )
    producer = SimpleNamespace(
        send_message=AsyncMock(side_effect=OSError("unavailable") if case.startswith("publish_error") else None)
    )
    vacancies = SimpleNamespace(
        get_template=AsyncMock(return_value=SimpleNamespace(snapshot=SimpleNamespace(cv_policy=CvPolicy.REQUIRED)))
    )
    use_case = UploadAttemptCVUseCase(CompletionUow(repository, vacancies), storage, producer)
    if case in {"missing", "storage_error", "publish_error", "publish_error_missing"}:
        with pytest.raises(AssessmentFlowError):
            await use_case(attempt_id, b"%PDF-1.7\nfixture", "candidate.pdf", "application/pdf")
        if case.startswith("publish_error"):
            if case == "publish_error":
                assert attempt.status == "failed" and attempt.failure_code == "PUBLISH_FAILED"
            upload = repository.create_cv_upload.call_args.args[0]
            assert upload.status == "failed" and upload.error_code == "PUBLISH_FAILED"
        else:
            producer.send_message.assert_not_awaited()
        return
    result = await use_case(attempt_id, b"%PDF-1.7\nfixture", "candidate.pdf", "application/pdf")
    if case == "existing":
        assert result is existing
        storage.put_object.assert_not_awaited()
        producer.send_message.assert_not_awaited()
    else:
        import json

        assert attempt.status == "cv_processing"
        assert result.attempt_id == attempt_id and result.correlation_id == attempt.cv_correlation_id
        assert result.s3_object_key.startswith(f"assessment-cvs/{attempt_id}/")
        payload = json.loads(producer.send_message.call_args.args[0])
        assert payload["correlation_id"] == str(result.correlation_id)
        assert payload["user_id"] == str(attempt_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing", "status", "vacancy", "inactive", "template", "cv"])
async def test_context_rejects_incomplete_persisted_state(case):
    attempt, invitation = _state()
    repository = _AssessmentRepository(attempt, invitation)
    vacancy = SimpleNamespace(
        id=invitation.vacancy_id, organization_id=invitation.organization_id, status="active", job_description=""
    )
    template = SimpleNamespace(version=1, snapshot=SimpleNamespace(cv_policy=CvPolicy.REQUIRED))
    if case == "missing":
        repository.get_attempt_with_invitation = AsyncMock(return_value=None)
    if case == "status":
        attempt.status = "created"
    if case == "cv":
        attempt.cv_correlation_id = None
    if case == "inactive":
        vacancy.status = "draft"
    vacancies = _VacancyRepository(vacancy, template)
    if case == "vacancy":
        vacancies.get_by_id_and_organization_id = AsyncMock(return_value=None)
    if case == "template":
        vacancies.get_template = AsyncMock(return_value=None)
    with pytest.raises(NotFoundError if case == "missing" else AssessmentFlowError):
        await GetAssessmentContextUseCase(CompletionUow(repository, vacancies))(attempt.id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["missing", "invitation", "vacancy", "bad_status", "same_result", "conflicting_result"]
)
async def test_completion_rejects_invalid_context_and_preserves_registered_result(case):
    attempt, invitation = _state()
    event = _event(attempt, invitation)
    repository = _AssessmentRepository(attempt, invitation)
    if case == "missing":
        repository.get_attempt_with_invitation = AsyncMock(return_value=None)
    if case in {"invitation", "vacancy"}:
        event = event.model_copy(update={case + "_id": uuid4()})
    if case == "bad_status":
        attempt.status = "failed"
    if case in {"same_result", "conflicting_result"}:
        attempt.status = "completed"
        attempt.interview_session_id = event.session_id
        attempt.report_reference = event.report_reference if case == "same_result" else "original-report"
    use_case = RegisterAssessmentCompletionUseCase(CompletionUow(repository))
    if case == "same_result":
        assert await use_case(event) is attempt
    else:
        with pytest.raises(AssessmentFlowError):
            await use_case(event)
    assert repository.outbox_messages == [] and repository.audit_entries == []
    if case == "conflicting_result":
        assert attempt.report_reference == "original-report"


@pytest.mark.asyncio
async def test_list_candidates_delegates_tenant_and_pagination():
    repository = SimpleNamespace(list_attempts_for_vacancy=AsyncMock(return_value=["candidate"]))
    organization_id, vacancy_id = uuid4(), uuid4()
    assert await ListCandidatesUseCase(CompletionUow(repository))(organization_id, vacancy_id, 20, 40) == ["candidate"]
    repository.list_attempts_for_vacancy.assert_awaited_once_with(organization_id, vacancy_id, 20, 40)


@pytest.mark.asyncio
async def test_report_without_reference_is_not_audited_as_viewed():
    attempt = SimpleNamespace(report_reference=None)
    repository = SimpleNamespace(
        get_attempt_for_organization=AsyncMock(return_value=attempt), create_audit_entry=AsyncMock()
    )
    assert await GetAuthorizedReportUseCase(CompletionUow(repository))(uuid4(), uuid4(), uuid4()) is attempt
    repository.create_audit_entry.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["decision", "history"])
async def test_employer_operations_reject_foreign_attempt(action):
    repository = SimpleNamespace(
        get_attempt_for_organization=AsyncMock(return_value=None),
        upsert_decision=AsyncMock(),
        list_decision_history=AsyncMock(),
    )
    uow = CompletionUow(repository)
    with pytest.raises(NotFoundError):
        if action == "decision":
            await RecordHumanDecisionUseCase(uow)(uuid4(), uuid4(), HumanDecisionType.HOLD, None, uuid4())
        else:
            await ListHumanDecisionHistoryUseCase(uow)(uuid4(), uuid4())
    repository.upsert_decision.assert_not_awaited()
    repository.list_decision_history.assert_not_awaited()


@pytest.mark.asyncio
async def test_history_is_returned_only_for_authorized_attempt():
    repository = SimpleNamespace(
        get_attempt_for_organization=AsyncMock(return_value=object()),
        list_decision_history=AsyncMock(return_value=["created", "updated"]),
    )
    attempt_id = uuid4()
    assert await ListHumanDecisionHistoryUseCase(CompletionUow(repository))(uuid4(), attempt_id) == [
        "created",
        "updated",
    ]
    repository.list_decision_history.assert_awaited_once_with(attempt_id)
