from typing import Annotated, Any, Final
from uuid import UUID

from contracts.messaging.quiz_events import QuizAnswerInput, QuizInput
from fastapi import APIRouter, Query, Response

from platform_core.identity.public import CurrentUser
from platform_core.platform.clock import Clock
from platform_core.platform.http.errors import ErrorResponse, ErrorTable
from platform_core.platform.http.internal import InternalServiceGuard
from platform_core.platform.pagination import Cursor
from platform_core.quizzes.answering import NewAttempt, RateFlashcard, SubmitAnswer
from platform_core.quizzes.creation import CreateQuiz, GetQuizOptions, NewQuiz
from platform_core.quizzes.entities import QuizProgress
from platform_core.quizzes.errors import (
    AnswerNotExpectedError,
    AttemptNotRateableError,
    InvalidAnswerError,
    QuizInWorkError,
    QuizKeptByOrganizationError,
    QuizNotFoundError,
    QuizTopicNotFoundError,
)
from platform_core.quizzes.generation import GetWorkerInput
from platform_core.quizzes.reading import DeleteQuiz, ReadQuizzes
from platform_core.quizzes.schemas import (
    AnsweredResponse,
    AnswerRequest,
    DueFlashcardsResponse,
    IdempotencyKey,
    QuizListResponse,
    QuizOptionsResponse,
    QuizRequest,
    QuizResponse,
    RatingRequest,
)
from platform_core.workspaces.public import ACCESS_RESPONSES

type Responses = dict[int | str, dict[str, Any]]

QUIZ_ERRORS: ErrorTable = {
    QuizNotFoundError: ErrorResponse(404, "QUIZ_NOT_FOUND", "Quiz not found"),
    QuizTopicNotFoundError: ErrorResponse(404, "QUIZ_TOPIC_NOT_FOUND", "There is no own result about this topic"),
    InvalidAnswerError: ErrorResponse(422, "QUIZ_ANSWER_INVALID"),
    AnswerNotExpectedError: ErrorResponse(
        409, "QUIZ_ANSWER_NOT_EXPECTED", "The question is answered already, or the flashcard is not due yet"
    ),
    AttemptNotRateableError: ErrorResponse(409, "QUIZ_ATTEMPT_NOT_RATEABLE", "This answer cannot get a rating"),
    QuizInWorkError: ErrorResponse(409, "QUIZ_GENERATING", "Wait until the quiz is ready or has failed"),
    QuizKeptByOrganizationError: ErrorResponse(
        403, "QUIZ_KEPT_BY_ORGANIZATION", "Only a quiz of the personal workspace can be deleted"
    ),
}
CREATE_RESPONSES: Final[Responses] = {
    200: {"model": QuizResponse, "description": "The quiz that the first request with this key created"},
    403: {
        "description": "The role does not allow it, the organization has turned self-training off"
        " (SELF_TRAINING_DISABLED) or the trial needs a verified email (EMAIL_NOT_VERIFIED)"
    },
    404: {"description": "Unknown workspace, or no own result about the topic (QUIZ_TOPIC_NOT_FOUND)"},
    409: {
        "description": "The quizzes are used up (QUIZ_LIMIT_EXCEEDED), there is no plan (PLAN_REQUIRED) or the key"
        " belongs to another request (IDEMPOTENCY_KEY_REUSED)"
    },
}
ANSWER_RESPONSES: Final[Responses] = {
    **ACCESS_RESPONSES,
    200: {"model": AnsweredResponse, "description": "The answer that the first request with this key sent"},
    409: {
        "description": "The question takes no answer now (QUIZ_ANSWER_NOT_EXPECTED) or the key belongs to another"
        " answer (IDEMPOTENCY_KEY_REUSED)"
    },
    422: {"description": "The answer does not fit the type of the question (QUIZ_ANSWER_INVALID)"},
}
RATING_RESPONSES: Final[Responses] = {
    **ACCESS_RESPONSES,
    409: {"description": "It is no flashcard, or it has another rating (QUIZ_ATTEMPT_NOT_RATEABLE)"},
}
LIST_RESPONSES: Final[Responses] = {
    **ACCESS_RESPONSES,
    422: {"description": "The cursor is not from a previous answer (CURSOR_INVALID)"},
}
DELETE_RESPONSES: Final[Responses] = {
    **ACCESS_RESPONSES,
    403: {"description": "An organization keeps the quizzes for its term (QUIZ_KEPT_BY_ORGANIZATION)"},
    409: {"description": "The questions are not written yet (QUIZ_GENERATING)"},
}


def create_quizzes_router(
    get_options: GetQuizOptions,
    create_quiz: CreateQuiz,
    read: ReadQuizzes,
    delete_quiz: DeleteQuiz,
    submit_answer: SubmitAnswer,
    rate_flashcard: RateFlashcard,
    clock: Clock,
) -> APIRouter:
    router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["Quizzes"])

    @router.get("/quiz-options", responses=ACCESS_RESPONSES)
    async def get_quiz_options(workspace_id: UUID, user: CurrentUser) -> QuizOptionsResponse:
        """Return the weak topics of the own interviews as the suggestions for a quiz."""
        return QuizOptionsResponse.from_options(await get_options(workspace_id, user.user_id))

    @router.post("/quizzes", status_code=201, responses=CREATE_RESPONSES)
    async def create_new_quiz(
        workspace_id: UUID, user: CurrentUser, body: QuizRequest, key: IdempotencyKey, response: Response
    ) -> QuizResponse:
        """Order a quiz. The questions come later, so read the quiz until its status is ``ready`` or ``failed``."""
        quiz, is_new = await create_quiz(
            NewQuiz(
                workspace_id=workspace_id,
                user_id=user.user_id,
                idempotency_key=key,
                topic=body.to_topic(),
                level=body.level,
                language=body.language,
                question_count=body.question_count,
            )
        )
        response.headers["Cache-Control"] = "no-store"
        if is_new:
            return QuizResponse.from_quiz(QuizProgress(quiz, []), clock())
        response.status_code = 200
        return QuizResponse.from_quiz(await read.get(workspace_id, user.user_id, quiz.id), clock())

    @router.get("/quizzes", responses=LIST_RESPONSES)
    async def get_quizzes(
        workspace_id: UUID,
        user: CurrentUser,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=200, description="next_cursor of the previous page")] = None,
    ) -> QuizListResponse:
        """Return the own quizzes in this workspace, the newest first. Nobody sees the ones of other people."""
        after = Cursor.decode(cursor) if cursor is not None else None
        return QuizListResponse.from_page(await read.get_page(workspace_id, user.user_id, limit=limit, after=after))

    @router.get("/quizzes/{quiz_id}", responses=ACCESS_RESPONSES)
    async def get_quiz(workspace_id: UUID, quiz_id: UUID, user: CurrentUser, response: Response) -> QuizResponse:
        found = await read.get(workspace_id, user.user_id, quiz_id)
        response.headers["Cache-Control"] = "no-store"
        return QuizResponse.from_quiz(found, clock())

    @router.delete("/quizzes/{quiz_id}", status_code=204, responses=DELETE_RESPONSES)
    async def delete_own_quiz(workspace_id: UUID, quiz_id: UUID, user: CurrentUser) -> None:
        """Delete a ready or failed quiz with its answers. A ready one still counts in the limit."""
        await delete_quiz(workspace_id, user.user_id, quiz_id)

    @router.post("/quizzes/{quiz_id}/questions/{question_id}/attempts", status_code=201, responses=ANSWER_RESPONSES)
    async def answer_question(
        workspace_id: UUID,
        quiz_id: UUID,
        question_id: UUID,
        user: CurrentUser,
        body: AnswerRequest,
        key: IdempotencyKey,
        response: Response,
    ) -> AnsweredResponse:
        """Answer one question. The choices are graded at once, and an open answer is checked in the background."""
        answered = await submit_answer(
            NewAttempt(
                workspace_id=workspace_id,
                user_id=user.user_id,
                quiz_id=quiz_id,
                question_id=question_id,
                idempotency_key=key,
                answer=body.to_answer(),
            )
        )
        response.headers["Cache-Control"] = "no-store"
        if not answered.is_new:
            response.status_code = 200
        return AnsweredResponse.from_answered(answered, clock())

    @router.put("/quizzes/{quiz_id}/attempts/{attempt_id}/rating", responses=RATING_RESPONSES)
    async def rate_own_flashcard(
        workspace_id: UUID, quiz_id: UUID, attempt_id: UUID, user: CurrentUser, body: RatingRequest, response: Response
    ) -> AnsweredResponse:
        """Say how well the flashcard was remembered. It sets the day of the next review."""
        answered = await rate_flashcard(workspace_id, user.user_id, quiz_id, attempt_id, body.rating)
        response.headers["Cache-Control"] = "no-store"
        return AnsweredResponse.from_answered(answered, clock())

    @router.get("/quiz-reviews", responses=ACCESS_RESPONSES)
    async def get_due_flashcards(workspace_id: UUID, user: CurrentUser) -> DueFlashcardsResponse:
        """Return the flashcards of all own quizzes whose next day has come."""
        return DueFlashcardsResponse.from_progress(await read.find_reviews(workspace_id, user.user_id))

    return router


def create_internal_quizzes_router(get_input: GetWorkerInput, guard: InternalServiceGuard) -> APIRouter:
    router = APIRouter(prefix="/api/internal", tags=["Internal"], dependencies=[guard.dependency])

    @router.get("/quizzes/{quiz_id}/generation-input")
    async def get_generation_input(quiz_id: UUID) -> QuizInput:
        """Return the data for the questions, or 404 when nobody waits for them."""
        return await get_input.of_quiz(quiz_id)

    @router.get("/quiz-attempts/{attempt_id}/check-input")
    async def get_check_input(attempt_id: UUID) -> QuizAnswerInput:
        return await get_input.of_answer(attempt_id)

    return router
