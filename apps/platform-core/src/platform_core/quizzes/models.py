from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class QuizORM(Base):
    """The quizzes of one person in one workspace. ``session_id`` has no key, because the interview can be deleted."""

    __tablename__ = "quizzes"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", "idempotency_key", name="uq_quizzes_workspace_id_user_id_key"),
        CheckConstraint("status IN ('generating', 'ready', 'failed')", name="ck_quizzes_status"),
        CheckConstraint("(status = 'failed') = (failure IS NOT NULL)", name="ck_quizzes_failure"),
        CheckConstraint("(status = 'generating') = (due_at IS NOT NULL)", name="ck_quizzes_due_at"),
        CheckConstraint("level IN ('junior', 'middle', 'senior')", name="ck_quizzes_level"),
        CheckConstraint("language IN ('en', 'ru')", name="ck_quizzes_language"),
        CheckConstraint("(session_id IS NULL) = (topic_id IS NULL)", name="ck_quizzes_topic"),
        Index("ix_quizzes_user_id", "user_id"),
        Index("ix_quizzes_due_at", "due_at", postgresql_where=text("due_at IS NOT NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    topic_title: Mapped[str] = mapped_column(String(200))
    session_id: Mapped[UUID | None]
    topic_id: Mapped[str | None] = mapped_column(String(64))
    template_id: Mapped[UUID | None]
    level: Mapped[str] = mapped_column(String(16))
    language: Mapped[str] = mapped_column(String(2))
    question_count: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    failure: Mapped[str | None] = mapped_column(String(16))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requests: Mapped[int]
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(200))
    idempotency_key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class QuizQuestionORM(Base):
    """``choices`` say which of them are correct, so a row never goes to the API as it is."""

    __tablename__ = "quiz_questions"
    __table_args__ = (
        UniqueConstraint("quiz_id", "position", name="uq_quiz_questions_quiz_id_position"),
        CheckConstraint(
            "type IN ('single_choice', 'multiple_choice', 'open_question', 'flashcard')", name="ck_quiz_questions_type"
        ),
        CheckConstraint("review_at IS NULL OR type = 'flashcard'", name="ck_quiz_questions_review_at"),
        Index("ix_quiz_questions_review_at", "review_at", postgresql_where=text("review_at IS NOT NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    quiz_id: Mapped[UUID] = mapped_column(ForeignKey("quizzes.id", ondelete="CASCADE"))
    position: Mapped[int]
    type: Mapped[str] = mapped_column(String(32))
    prompt: Mapped[str] = mapped_column(Text)
    choices: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    reference_answer: Mapped[str | None] = mapped_column(Text)
    rubric: Mapped[list[str]] = mapped_column(JSONB)
    explanation: Mapped[str | None] = mapped_column(Text)
    review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class QuizAttemptORM(Base):
    """The unique key lets a repeated request find the attempt of the first one."""

    __tablename__ = "quiz_attempts"
    __table_args__ = (
        UniqueConstraint("question_id", "idempotency_key", name="uq_quiz_attempts_question_id_key"),
        CheckConstraint(
            "status IN ('checking', 'awaiting_rating', 'graded', 'failed')", name="ck_quiz_attempts_status"
        ),
        CheckConstraint(
            "(status = 'graded') = (score IS NOT NULL) AND (status = 'graded') = (is_correct IS NOT NULL)",
            name="ck_quiz_attempts_grade",
        ),
        CheckConstraint("score BETWEEN 0 AND 10", name="ck_quiz_attempts_score"),
        CheckConstraint("rating IN ('again', 'good', 'easy')", name="ck_quiz_attempts_rating"),
        CheckConstraint("(status = 'checking') = (due_at IS NOT NULL)", name="ck_quiz_attempts_due_at"),
        Index("ix_quiz_attempts_quiz_id", "quiz_id"),
        Index("ix_quiz_attempts_due_at", "due_at", postgresql_where=text("due_at IS NOT NULL")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    quiz_id: Mapped[UUID] = mapped_column(ForeignKey("quizzes.id", ondelete="CASCADE"))
    question_id: Mapped[UUID] = mapped_column(ForeignKey("quiz_questions.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    choice_ids: Mapped[list[str]] = mapped_column(JSONB)
    answer_text: Mapped[str | None] = mapped_column(Text)
    rating: Mapped[str | None] = mapped_column(String(8))
    score: Mapped[int | None]
    is_correct: Mapped[bool | None]
    covered_points: Mapped[list[int]] = mapped_column(JSONB)
    feedback: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requests: Mapped[int]
    idempotency_key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
