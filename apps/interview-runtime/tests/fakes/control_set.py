from dataclasses import dataclass

from shared_models.assessment import mocks
from shared_models.assessment.contracts import CvPolicy


@dataclass(frozen=True)
class ControlQuestion:
    """A question and an answer that neither a hint nor the reply after a skip may give away."""

    language: str
    skill: str
    question: str
    reference_answer: str


_TEMPLATE = mocks.mock_template(CvPolicy.REQUIRED)

CONTROL_SET = (
    *(
        ControlQuestion("en", _TEMPLATE.focus_by_id(item.focus_id).skill, item.text, item.reference_answer)
        for item in _TEMPLATE.custom_questions
        if item.reference_answer
    ),
    ControlQuestion(
        "en",
        "Concurrency",
        "How do you limit the number of parallel requests in asyncio?",
        "Use a semaphore around the call and gather the tasks",
    ),
    ControlQuestion("en", "Databases", "Which isolation level prevents phantom reads?", "Serializable"),
    ControlQuestion(
        "ru",
        "PostgreSQL",
        "Почему запрос не использует индекс по колонке с функцией?",
        "Нужен индекс по выражению, потому что обычный индекс хранит исходные значения колонки",
    ),
    ControlQuestion(
        "ru",
        "Kubernetes",
        "Чем отличаются проверки готовности и живости?",
        "Проверка готовности убирает под из балансировки, а проверка живости перезапускает контейнер",
    ),
)
