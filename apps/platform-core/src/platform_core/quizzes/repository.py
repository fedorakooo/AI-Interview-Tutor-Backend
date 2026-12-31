from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any
from uuid import UUID

from contracts.interview import InterviewLanguage, InterviewLevel
from contracts.messaging.quiz_events import QuizQuestionType
from sqlalchemy import delete, literal, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.platform.pagination import Cursor
from platform_core.quizzes.entities import (
    Answer,
    Attempt,
    AttemptStatus,
    Choice,
    FlashcardRating,
    Grade,
    Question,
    QuestionProgress,
    Quiz,
    QuizFailure,
    QuizProgress,
    QuizStatus,
    QuizTopic,
    WorkerTask,
)
from platform_core.quizzes.interfaces import IAttemptRepository, IQuizRepository
from platform_core.quizzes.models import QuizAttemptORM, QuizORM, QuizQuestionORM

FRESH = {"populate_existing": True}
IN_DATABASE_ONLY = {"synchronize_session": False}


class QuizRepository(IQuizRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, quiz_id: UUID, *, for_update: bool = False) -> Quiz | None:
        query = select(QuizORM).where(QuizORM.id == quiz_id)
        row = await self._session.scalar(query.with_for_update() if for_update else query, execution_options=FRESH)
        return _to_quiz(row) if row else None

    async def get_by_key(self, workspace_id: UUID, user_id: UUID, key: str) -> Quiz | None:
        row = await self._session.scalar(
            select(QuizORM).where(
                QuizORM.workspace_id == workspace_id, QuizORM.user_id == user_id, QuizORM.idempotency_key == key
            )
        )
        return _to_quiz(row) if row else None

    async def find_own(
        self, workspace_id: UUID, user_id: UUID, *, limit: int | None = None, after: Cursor | None = None
    ) -> list[Quiz]:
        query = select(QuizORM).where(QuizORM.workspace_id == workspace_id, QuizORM.user_id == user_id)
        if after is not None:
            last = tuple_(literal(after.created_at, QuizORM.created_at.type), literal(after.id, QuizORM.id.type))
            query = query.where(tuple_(QuizORM.created_at, QuizORM.id) < last)
        rows = await self._session.scalars(query.order_by(QuizORM.created_at.desc(), QuizORM.id.desc()).limit(limit))
        return [_to_quiz(row) for row in rows]

    async def read_progress(self, quizzes: Sequence[Quiz]) -> list[QuizProgress]:
        rows = await self._session.scalars(
            select(QuizQuestionORM)
            .where(QuizQuestionORM.quiz_id.in_([item.id for item in quizzes]))
            .order_by(QuizQuestionORM.position),
            execution_options=FRESH,
        )
        questions: dict[UUID, list[QuestionProgress]] = {item.id: [] for item in quizzes}
        for item in await self._add_attempts(rows.all()):
            questions[item.question.quiz_id].append(item)
        return [QuizProgress(item, questions[item.id]) for item in quizzes]

    async def find_due_flashcards(
        self, workspace_id: UUID, user_id: UUID, now: datetime, limit: int
    ) -> list[QuestionProgress]:
        rows = await self._session.scalars(
            select(QuizQuestionORM)
            .join(QuizORM, QuizORM.id == QuizQuestionORM.quiz_id)
            .where(QuizORM.workspace_id == workspace_id, QuizORM.user_id == user_id, QuizQuestionORM.review_at <= now)
            .order_by(QuizQuestionORM.review_at, QuizQuestionORM.id)
            .limit(limit)
        )
        return await self._add_attempts(rows.all())

    async def take_overdue(self, now: datetime) -> Quiz | None:
        row = await self._session.scalar(
            select(QuizORM)
            .where(QuizORM.due_at <= now)
            .order_by(QuizORM.due_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return _to_quiz(row) if row else None

    async def add(self, quiz: Quiz) -> None:
        self._session.add(
            QuizORM(
                id=quiz.id,
                workspace_id=quiz.workspace_id,
                user_id=quiz.user_id,
                topic_title=quiz.topic.title,
                session_id=quiz.topic.session_id,
                topic_id=quiz.topic.topic_id,
                template_id=quiz.topic.template_id,
                level=quiz.level,
                language=quiz.language,
                question_count=quiz.question_count,
                idempotency_key=quiz.idempotency_key,
                request_hash=quiz.request_hash,
                created_at=quiz.created_at,
                **_get_changing_values(quiz),
            )
        )
        await self._session.flush()

    async def save(self, quiz: Quiz) -> None:
        await self._session.execute(
            update(QuizORM).where(QuizORM.id == quiz.id).values(**_get_changing_values(quiz)),
            execution_options=IN_DATABASE_ONLY,
        )

    async def add_questions(self, questions: Sequence[Question]) -> None:
        self._session.add_all(
            QuizQuestionORM(
                id=item.id,
                quiz_id=item.quiz_id,
                position=item.position,
                type=item.type,
                prompt=item.prompt,
                choices=[asdict(choice) for choice in item.choices],
                reference_answer=item.reference_answer,
                rubric=list(item.rubric),
                explanation=item.explanation,
                review_at=item.review_at,
            )
            for item in questions
        )
        await self._session.flush()

    async def save_review(self, question: Question) -> None:
        await self._session.execute(
            update(QuizQuestionORM).where(QuizQuestionORM.id == question.id).values(review_at=question.review_at),
            execution_options=IN_DATABASE_ONLY,
        )

    async def delete(self, quiz_id: UUID) -> None:
        await self._session.execute(delete(QuizORM).where(QuizORM.id == quiz_id), execution_options=IN_DATABASE_ONLY)

    async def delete_of_person(self, user_id: UUID) -> list[UUID]:
        # The deletion waits for a result that is being recorded and returns the status after it.
        deleted = await self._session.execute(
            delete(QuizORM).where(QuizORM.user_id == user_id).returning(QuizORM.id, QuizORM.status),
            execution_options=IN_DATABASE_ONLY,
        )
        return [row.id for row in deleted if row.status == QuizStatus.GENERATING]

    async def delete_from_workspace(
        self, workspace_id: UUID, *, before: datetime | None = None, user_ids: Sequence[UUID] | None = None
    ) -> int:
        query = delete(QuizORM).where(QuizORM.workspace_id == workspace_id)
        if before is not None:
            query = query.where(QuizORM.created_at < before)
        if user_ids is not None:
            query = query.where(QuizORM.user_id.in_(user_ids))
        deleted = await self._session.scalars(query.returning(QuizORM.id), execution_options=IN_DATABASE_ONLY)
        return len(deleted.all())

    async def _add_attempts(self, rows: Sequence[QuizQuestionORM]) -> list[QuestionProgress]:
        found = await self._session.scalars(
            select(QuizAttemptORM)
            .where(QuizAttemptORM.question_id.in_([row.id for row in rows]))
            .order_by(QuizAttemptORM.created_at, QuizAttemptORM.id),
            execution_options=FRESH,
        )
        attempts: dict[UUID, list[Attempt]] = {row.id: [] for row in rows}
        for item in found:
            attempts[item.question_id].append(_to_attempt(item))
        return [QuestionProgress(_to_question(row), attempts[row.id]) for row in rows]


class AttemptRepository(IAttemptRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, attempt_id: UUID, *, for_update: bool = False) -> Attempt | None:
        query = select(QuizAttemptORM).where(QuizAttemptORM.id == attempt_id)
        row = await self._session.scalar(query.with_for_update() if for_update else query, execution_options=FRESH)
        return _to_attempt(row) if row else None

    async def take_overdue(self, now: datetime) -> Attempt | None:
        row = await self._session.scalar(
            select(QuizAttemptORM)
            .where(QuizAttemptORM.due_at <= now)
            .order_by(QuizAttemptORM.due_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return _to_attempt(row) if row else None

    async def add(self, attempt: Attempt) -> None:
        self._session.add(
            QuizAttemptORM(
                id=attempt.id,
                quiz_id=attempt.quiz_id,
                question_id=attempt.question_id,
                choice_ids=list(attempt.answer.choice_ids),
                answer_text=attempt.answer.text,
                idempotency_key=attempt.idempotency_key,
                request_hash=attempt.request_hash,
                created_at=attempt.created_at,
                **_get_changing_attempt_values(attempt),
            )
        )
        await self._session.flush()

    async def save(self, attempt: Attempt) -> None:
        await self._session.execute(
            update(QuizAttemptORM)
            .where(QuizAttemptORM.id == attempt.id)
            .values(**_get_changing_attempt_values(attempt)),
            execution_options=IN_DATABASE_ONLY,
        )


def _get_changing_values(quiz: Quiz) -> dict[str, Any]:
    return {
        "status": quiz.status,
        "failure": quiz.failure,
        "due_at": quiz.task.due_at,
        "requests": quiz.task.requests,
        "prompt_version": quiz.prompt_version,
        "model": quiz.model,
    }


def _get_changing_attempt_values(attempt: Attempt) -> dict[str, Any]:
    grade = attempt.grade
    return {
        "status": attempt.status,
        "rating": attempt.rating,
        "score": grade.score if grade else None,
        "is_correct": grade.is_correct if grade else None,
        "covered_points": list(grade.covered_points) if grade else [],
        "feedback": grade.feedback if grade else None,
        "due_at": attempt.task.due_at,
        "requests": attempt.task.requests,
        "finished_at": attempt.finished_at,
    }


def _to_quiz(row: QuizORM) -> Quiz:
    return Quiz(
        id=row.id,
        workspace_id=row.workspace_id,
        user_id=row.user_id,
        topic=QuizTopic(
            title=row.topic_title, session_id=row.session_id, topic_id=row.topic_id, template_id=row.template_id
        ),
        level=InterviewLevel(row.level),
        language=InterviewLanguage(row.language),
        question_count=row.question_count,
        idempotency_key=row.idempotency_key,
        request_hash=row.request_hash,
        created_at=row.created_at,
        status=QuizStatus(row.status),
        failure=QuizFailure(row.failure) if row.failure else None,
        task=WorkerTask(row.due_at, row.requests),
        prompt_version=row.prompt_version,
        model=row.model,
    )


def _to_question(row: QuizQuestionORM) -> Question:
    return Question(
        id=row.id,
        quiz_id=row.quiz_id,
        position=row.position,
        type=QuizQuestionType(row.type),
        prompt=row.prompt,
        choices=tuple(Choice(**item) for item in row.choices),
        reference_answer=row.reference_answer,
        rubric=tuple(row.rubric),
        explanation=row.explanation,
        review_at=row.review_at,
    )


def _to_attempt(row: QuizAttemptORM) -> Attempt:
    grade = None
    if row.score is not None and row.is_correct is not None:
        grade = Grade(
            score=row.score,
            is_correct=row.is_correct,
            covered_points=tuple(row.covered_points),
            feedback=row.feedback,
        )
    return Attempt(
        id=row.id,
        quiz_id=row.quiz_id,
        question_id=row.question_id,
        idempotency_key=row.idempotency_key,
        request_hash=row.request_hash,
        answer=Answer(choice_ids=tuple(row.choice_ids), text=row.answer_text),
        status=AttemptStatus(row.status),
        created_at=row.created_at,
        rating=FlashcardRating(row.rating) if row.rating else None,
        grade=grade,
        finished_at=row.finished_at,
        task=WorkerTask(row.due_at, row.requests),
    )
