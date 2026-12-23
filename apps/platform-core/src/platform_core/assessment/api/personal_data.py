from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from platform_core.assessment.adapters.unit_of_work import AssessmentUnitOfWork
from platform_core.assessment.api.schemas import InterviewResponse, ReportResponse
from platform_core.assessment.application.history import HistoryEntry, Report
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.pagination import Cursor
from platform_core.training.public import SessionStatus, find_own_sessions

PAGE_SIZE = 100


@dataclass(frozen=True)
class ExportedInterview:
    """``data`` is ready for JSON. The transcript is in Interview Runtime, so the caller asks for it later."""

    session_id: UUID
    has_transcript: bool
    data: dict[str, Any] = field(repr=False)


async def export_interviews(workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> list[ExportedInterview]:
    """Return all interviews of one person with their reports and complaints, the newest first. Check no access."""
    own, found, after = AssessmentUnitOfWork.sharing(uow), [], None
    while True:
        sessions = await find_own_sessions(workspace_id, user_id, uow, limit=PAGE_SIZE, after=after)
        assessments = await own.assessments.find_by_sessions([item.id for item in sessions])
        for session in sessions:
            assessment = assessments.get(session.id)
            data = InterviewResponse.from_entry(HistoryEntry(session, assessment)).model_dump(mode="json")
            data["complaint"] = None
            if assessment is not None:
                report = Report(
                    assessment=assessment,
                    scores=await own.assessments.get_scores(assessment.id),
                    details=await own.assessments.get_details(assessment.id),
                )
                data["report"] = ReportResponse.from_report(report).model_dump(mode="json")
                if feedback := await own.feedback.get_by_assessment(assessment.id):
                    data["complaint"] = {"comment": feedback.comment, "created_at": feedback.created_at.isoformat()}
            has_transcript = session.status in (SessionStatus.COMPLETED, SessionStatus.ABANDONED)
            found.append(ExportedInterview(session.id, has_transcript, data))
        if len(sessions) < PAGE_SIZE:
            return found
        after = Cursor(sessions[-1].created_at, sessions[-1].id)
