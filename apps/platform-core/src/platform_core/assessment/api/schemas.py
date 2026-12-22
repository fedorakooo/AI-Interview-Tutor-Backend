from collections.abc import Iterable
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.assessment.application.history import HistoryEntry, HistoryPage, Report
from platform_core.assessment.domain.assessment import AssessmentStatus
from platform_core.assessment.domain.progress import Change, TopicProgress
from platform_core.assessment.domain.report import TopicDetails
from platform_core.assessment.domain.scoring import TopicScore, Verdict
from platform_core.assessment.domain.session_result import EvidenceLevel, Message
from platform_core.training.public import SessionStatus


class TranscriptMessageResponse(BaseModel):
    seq: int = Field(description="The answers of a report refer to it in answer_seq")
    role: Literal["interviewer", "candidate"]
    text: str
    is_skipped: bool


class TranscriptResponse(BaseModel):
    messages: list[TranscriptMessageResponse]

    @classmethod
    def from_messages(cls, messages: Iterable[Message]) -> "TranscriptResponse":
        return cls(messages=[TranscriptMessageResponse.model_validate(item, from_attributes=True) for item in messages])


class ReportStateResponse(BaseModel):
    status: AssessmentStatus
    overall_score: int | None = Field(description="Empty in a partial report and before the scores")
    is_partial: bool | None = Field(description="True when a required topic is not assessed. Empty before the scores")


class InterviewResponse(BaseModel):
    id: UUID
    title: str
    status: SessionStatus
    level: InterviewLevel
    language: InterviewLanguage
    template_version_id: UUID | None = Field(description="Empty for an interview from a pasted text")
    created_at: datetime
    start_deadline: datetime
    started_at: datetime | None
    finished_at: datetime | None
    report: ReportStateResponse | None = Field(description="Empty before the end of the interview and without a result")

    @classmethod
    def from_entry(cls, entry: HistoryEntry) -> "InterviewResponse":
        session, assessment = entry.session, entry.assessment
        return cls(
            id=session.id,
            title=session.title,
            status=session.status,
            level=session.level,
            language=session.language,
            template_version_id=session.template_version_id,
            created_at=session.created_at,
            start_deadline=session.start_deadline,
            started_at=session.started_at,
            finished_at=session.finished_at,
            report=(
                ReportStateResponse(
                    status=assessment.status,
                    overall_score=assessment.overall_score,
                    is_partial=assessment.is_partial,
                )
                if assessment
                else None
            ),
        )


class InterviewListResponse(BaseModel):
    interviews: list[InterviewResponse]
    next_cursor: str | None = Field(description="Send it as cursor for the next page. Empty on the last page")

    @classmethod
    def from_page(cls, page: HistoryPage) -> "InterviewListResponse":
        return cls(
            interviews=[InterviewResponse.from_entry(item) for item in page.entries],
            next_cursor=page.next_cursor.encode() if page.next_cursor else None,
        )


class ReportAnswerResponse(BaseModel):
    answer_seq: int = Field(description="The place of the answer in the transcript")
    level: EvidenceLevel
    quotes: list[str] = Field(description="Exact words of the person. Empty for a skipped question")
    is_assisted: bool = Field(description="The person took a hint. It does not lower the score")
    is_skipped: bool


class ReportTopicResponse(BaseModel):
    topic_id: str
    title: str
    required: bool
    weight: int
    verdict: Verdict
    is_assisted: bool = Field(description="At least one answer was given after a hint")
    explanation: str | None = Field(description="Empty until the texts are ready, and without them")
    improvement: str | None = Field(description="What to prepare further. Empty like explanation")
    covered: list[str]
    missed: list[str]
    answers: list[ReportAnswerResponse]

    @classmethod
    def from_topic(cls, score: TopicScore, details: TopicDetails | None) -> "ReportTopicResponse":
        answers = details.evidence if details else ()
        return cls(
            topic_id=score.topic_id,
            title=score.title,
            required=score.required,
            weight=score.weight,
            verdict=score.verdict,
            is_assisted=any(item.is_assisted for item in answers),
            explanation=details.explanation if details else None,
            improvement=details.improvement if details else None,
            covered=list(details.covered) if details else [],
            missed=list(details.missed) if details else [],
            answers=[ReportAnswerResponse.model_validate(item, from_attributes=True) for item in answers],
        )


class ReportResponse(ReportStateResponse):
    session_id: UUID
    summary: str | None = Field(description="Empty before the scores")
    topics: list[ReportTopicResponse] = Field(description="In the order of the template. Empty before the scores")
    created_at: datetime
    finished_at: datetime | None

    @classmethod
    def from_report(cls, report: Report) -> "ReportResponse":
        assessment, details = report.assessment, report.details
        by_topic = {item.topic_id: item for item in details.topics} if details else {}
        return cls(
            session_id=assessment.session_id,
            status=assessment.status,
            overall_score=assessment.overall_score,
            is_partial=assessment.is_partial,
            summary=details.summary if details else None,
            topics=[ReportTopicResponse.from_topic(item, by_topic.get(item.topic_id)) for item in report.scores],
            created_at=assessment.created_at,
            finished_at=assessment.finished_at,
        )


class TopicResultResponse(BaseModel):
    session_id: UUID
    finished_at: datetime
    level: InterviewLevel
    verdict: Verdict
    is_assisted: bool = Field(
        description="At least one answer was given after a hint. False once the texts of the report are deleted"
    )
    is_report_partial: bool = Field(description="A required topic of this interview is not assessed")


class TopicProgressResponse(BaseModel):
    topic_id: str = Field(description="Unique only together with template_id")
    template_id: UUID | None = Field(description="Empty for an interview from a pasted text")
    title: str = Field(description="As in the latest interview")
    is_recurring_weakness: bool = Field(description="The two latest assessed results are weak")
    change: Change | None = Field(
        description="From the previous assessed verdict to the latest one. Empty with fewer than two"
    )
    results: list[TopicResultResponse] = Field(description="The oldest first")


class TrainingProgressResponse(BaseModel):
    topics: list[TopicProgressResponse] = Field(description="The topics of the latest interview first")

    @classmethod
    def from_topics(cls, topics: Iterable[TopicProgress]) -> "TrainingProgressResponse":
        return cls(topics=[TopicProgressResponse.model_validate(item, from_attributes=True) for item in topics])
