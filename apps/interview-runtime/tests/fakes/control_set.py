from dataclasses import dataclass

from shared_models.assessment import CvPolicy

from tests.fakes.template import mock_template, mock_topic


@dataclass(frozen=True)
class ControlQuestion:
    """A question and an answer that neither a hint nor the reply after a skip may give away."""

    language: str
    skill: str
    question: str
    reference_answer: str


_TEMPLATE = mock_template(CvPolicy.REQUIRED)

CONTROL_SET = (
    *(
        ControlQuestion("en", mock_topic(_TEMPLATE, item.focus_id).skill, item.text, item.reference_answer)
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
