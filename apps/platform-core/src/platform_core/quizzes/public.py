"""What the other modules may use from Quizzes."""

from typing import Any
from uuid import UUID

from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.quizzes.entities import QuestionProgress
from platform_core.quizzes.repository import QuizRepository

__all__ = ["export_quizzes"]


async def export_quizzes(workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork) -> list[dict[str, Any]]:
    """Return the own quizzes for the copy of the data. The solutions of the open questions are left out."""
    quizzes = QuizRepository(uow.session)
    found = await quizzes.find_own(workspace_id, user_id)
    return [
        {
            "id": str(item.quiz.id),
            "topic": item.quiz.topic.title,
            "level": item.quiz.level.value,
            "language": item.quiz.language.value,
            "status": item.quiz.status.value,
            "created_at": item.quiz.created_at.isoformat(),
            "questions": [_export(question) for question in item.questions],
        }
        for item in await quizzes.read_progress(found)
    ]


def _export(progress: QuestionProgress) -> dict[str, Any]:
    question, is_revealed = progress.question, progress.is_revealed
    return {
        "type": question.type.value,
        "prompt": question.prompt,
        "choices": [{"id": item.id, "text": item.text} for item in question.choices],
        "correct_choice_ids": question.correct_choice_ids if is_revealed else None,
        "reference_answer": question.reference_answer if is_revealed else None,
        "explanation": question.explanation if is_revealed else None,
        "review_at": question.review_at.isoformat() if question.review_at else None,
        "answers": [
            {
                "choice_ids": list(item.answer.choice_ids),
                "text": item.answer.text,
                "rating": item.rating.value if item.rating else None,
                "score": item.grade.score if item.grade else None,
                "is_correct": item.grade.is_correct if item.grade else None,
                "feedback": item.grade.feedback if item.grade else None,
                "created_at": item.created_at.isoformat(),
            }
            for item in progress.attempts
        ],
    }
