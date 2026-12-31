import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from contracts.interview import InterviewLanguage, InterviewLevel

from platform_core.assessment.public import TopicProgress, get_topic_progress
from platform_core.billing.public import IQuizUsage
from platform_core.identity.public import get_account
from platform_core.platform.clock import Clock
from platform_core.quizzes.entities import Quiz, QuizTopic
from platform_core.quizzes.errors import QuizTopicNotFoundError
from platform_core.quizzes.interfaces import IQuizzesUnitOfWork
from platform_core.quizzes.worker_requests import WorkerRequests
from platform_core.training.public import IdempotencyConflictError, check_self_training
from platform_core.workspaces.public import (
    Permission,
    WorkspaceAccessDeniedError,
    WorkspaceKind,
    hold_open_workspace,
    require_access,
)


@dataclass(frozen=True)
class InterviewTopic:
    """A topic of an own interview, as the dynamics of the topics shows it."""

    session_id: UUID
    topic_id: str


@dataclass(frozen=True, kw_only=True)
class NewQuiz:
    """``topic`` is a topic of an interview or a title that the person typed."""

    workspace_id: UUID
    user_id: UUID
    idempotency_key: str
    topic: InterviewTopic | str = field(repr=False)
    level: InterviewLevel
    language: InterviewLanguage
    question_count: int


@dataclass(frozen=True)
class QuizOptions:
    is_available: bool
    weak_topics: list[TopicProgress]


class GetQuizOptions:
    """Says whether a new quiz can be created and which topics were weak in the interviews of this workspace."""

    def __init__(self, unit_of_work: Callable[[], IQuizzesUnitOfWork], usage: IQuizUsage) -> None:
        self._unit_of_work = unit_of_work
        self._usage = usage

    async def __call__(self, workspace_id: UUID, user_id: UUID) -> QuizOptions:
        async with self._unit_of_work() as uow:
            access = await require_access(workspace_id, user_id, Permission.VIEW, uow)
            workspace = access.workspace
            is_allowed = workspace.kind == WorkspaceKind.PERSONAL or workspace.personal_features_enabled
            is_available = is_allowed and await self._usage.is_available(workspace_id, uow)
            weak = [item for item in await get_topic_progress(workspace_id, user_id, uow) if item.is_weak]
        return QuizOptions(is_available, sorted(weak, key=lambda item: not item.is_recurring_weakness))


class CreateQuiz:
    def __init__(
        self,
        unit_of_work: Callable[[], IQuizzesUnitOfWork],
        usage: IQuizUsage,
        requests: WorkerRequests,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._usage = usage
        self._requests = requests
        self._clock = clock

    async def __call__(self, new: NewQuiz) -> tuple[Quiz, bool]:
        """Return the quiz and whether this request created it."""
        async with self._unit_of_work() as uow:
            # The lock lets one creation of a person run at a time, so a parallel repeat finds the quiz of the first.
            account = await get_account(new.user_id, uow, for_update=True)
            workspace = await hold_open_workspace(new.workspace_id, uow)
            await require_access(new.workspace_id, new.user_id, Permission.TAKE_INTERVIEWS, uow)
            if account is None or account.is_blocked:
                raise WorkspaceAccessDeniedError()

            request_hash = _hash_request(new)
            if existing := await uow.quizzes.get_by_key(new.workspace_id, new.user_id, new.idempotency_key):
                if existing.request_hash != request_hash:
                    raise IdempotencyConflictError()
                return existing, False

            check_self_training(workspace)
            now = self._clock()
            quiz = Quiz(
                workspace_id=new.workspace_id,
                user_id=new.user_id,
                topic=await _find_topic(new, uow),
                level=new.level,
                language=new.language,
                question_count=new.question_count,
                idempotency_key=new.idempotency_key,
                request_hash=request_hash,
                created_at=now,
            )
            quiz.task.request(now)
            await uow.quizzes.add(quiz)
            await self._usage.use(new.workspace_id, quiz.id, uow)
            await self._requests.write(quiz, uow)
            uow.audit.record(
                "quiz.created",
                actor_user_id=new.user_id,
                target_type="quiz",
                target_id=quiz.id,
                workspace_id=new.workspace_id,
            )
            return quiz, True


async def _find_topic(new: NewQuiz, uow: IQuizzesUnitOfWork) -> QuizTopic:
    """The title of a topic of an interview comes from the stored scores and not from the request."""
    topic = new.topic
    if isinstance(topic, str):
        return QuizTopic(title=topic)
    for item in await get_topic_progress(new.workspace_id, new.user_id, uow):
        if item.topic_id == topic.topic_id and any(result.session_id == topic.session_id for result in item.results):
            return QuizTopic(
                title=item.title,
                session_id=topic.session_id,
                topic_id=topic.topic_id,
                template_id=item.template_id,
            )
    raise QuizTopicNotFoundError()


def _hash_request(new: NewQuiz) -> str:
    """Tell a repeated request from another one with the same key."""
    topic = [str(new.topic.session_id), new.topic.topic_id] if isinstance(new.topic, InterviewTopic) else new.topic
    content = [topic, new.level, new.language, new.question_count]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()
