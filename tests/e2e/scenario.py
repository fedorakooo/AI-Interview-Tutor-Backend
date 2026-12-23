"""Scripted data shared by the tests and the fake LLM server."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Turn:
    """One interviewer message, the candidate answer to it, and what the evaluator returns for that answer."""

    question: str
    answer: str
    evidence: dict | None
    covered_must_cover: tuple[str, ...] = ()


PYTHON_QUOTE = "A semaphore limits how many requests run at the same time"
DATABASE_QUOTE = "I compare the query plan before and after adding an index"
RED_FLAG = "Blames other people"

TURNS = (
    Turn(
        question="How would you limit concurrent calls to an external API?",
        answer=f"{PYTHON_QUOTE} and each call gets its own timeout.",
        evidence={
            "focus_id": "python",
            "level": "strong",
            "matched_signals": ["Names a concurrency primitive"],
            "quotes": [PYTHON_QUOTE],
            "reasoning": "Names a semaphore and explains its purpose.",
        },
        covered_must_cover=("Concurrency limits",),
    ),
    Turn(
        question="How do you find out why a query is slow?",
        answer="I have not decided yet and would like to think about it.",
        evidence=None,
    ),
    Turn(
        question="Which tool shows what the database does with that query?",
        answer=f"{DATABASE_QUOTE} on production sized data.",
        evidence={
            "focus_id": "databases",
            "level": "adequate",
            "matched_signals": [],
            "quotes": [DATABASE_QUOTE],
            "reasoning": "Uses the query plan.",
        },
    ),
)
# The model gets the language in its instructions, so this answer proves that the choice of the person reached it.
RUSSIAN_REQUEST = "Conduct the interview in this language: ru."
RUSSIAN_QUESTION = "Здравствуйте! Расскажите о своём опыте."
RUSSIAN_SUMMARY = "Вы начали интервью и пропустили один вопрос."
# The instructions of the hint writer contain this phrase.
HINT_REQUEST = "asks for a hint"
HINT = "Вспомните, где вы уже встречали такую задачу."
# The text that an extension orders through the text tasks.
WRITTEN_TEXT = "Уверенно работает с конкурентностью. Стоит повторить планы запросов."
CLOSING = "Thank you for your time. The interview is finished."

TEMPLATE = {
    "schema_version": 2,
    "mode": "technical",
    "question_count": 6,
    "duration_minutes": 30,
    "attempt_limit": 1,
    "language": "en",
    "cv_policy": "required",
    "brief": "Concurrency and database skills",
    "red_flags": [RED_FLAG],
    "criteria": [
        {
            "id": "python",
            "skill": "Python concurrency",
            "required": True,
            "weight": 60,
            "expected_level": "middle",
            "strong_signals": ["Names a concurrency primitive"],
            "must_cover": ["Concurrency limits"],
            "min_evidence": 1,
            "max_questions": 2,
        },
        {
            "id": "databases",
            "skill": "Databases",
            "required": False,
            "weight": 40,
            "expected_level": "middle",
            "must_cover": ["Indexes"],
            "min_evidence": 1,
            "max_questions": 2,
        },
    ],
    "custom_questions": [
        {
            "focus_id": "python",
            "text": "Limit concurrent calls to an external API",
            "reference_answer": "Use a semaphore",
            "required": True,
        }
    ],
}

REPORT_SUMMARY = "Strong on concurrency, adequate on databases."
REPORT_TEXTS = {
    "overall_summary": REPORT_SUMMARY,
    "focus": [
        {
            "focus_id": "python",
            "summary_short": "Limits concurrency correctly",
            "rationale": "The answer names a semaphore.",
            "reference_comparison": "Matches the reference answer.",
        },
        {"focus_id": "databases", "summary_short": "Uses query plans", "rationale": "The answer compares plans."},
    ],
    # The quote is not in the transcript, so the service must drop this finding.
    "red_flags": [{"flag": RED_FLAG, "quotes": ["It was their fault"], "reasoning": "Invented by the model."}],
}

DRAFT_BRIEF = "Check asynchronous programming and SQL tuning"
TEMPLATE_DRAFT = {
    "mode": "technical",
    "question_count": 8,
    "duration_minutes": 40,
    "focus_areas": [
        {"skill": "Async programming", "required": True, "weight": 3},
        {"skill": "SQL tuning", "weight": 1},
    ],
}

JOB_TEXT = "Backend developer who tunes SQL and builds REST services"
JOB_DRAFT = {
    "title": "Backend developer",
    "topics": [
        {"skill": "SQL", "required": True, "weight": 2},
        {"skill": "REST", "weight": 1},
        {"skill": "Docker", "weight": 1},
    ],
}

CV_PHRASE = "Built inventory services for the Northwind warehouse"
CV_LINES = (
    "Robin Sample",
    "Backend Developer",
    "Experience",
    CV_PHRASE,
    "Skills: Python, PostgreSQL, RabbitMQ",
)
CV_DATA = {
    "user_name": "Robin Sample",
    "specialization": "Backend Developer",
    "pet_projects": [],
    "education": [],
    "experience": [
        {
            "company": "Northwind",
            "role": "Backend Developer",
            "start_date": None,
            "end_date": None,
            "responsibilities": [CV_PHRASE],
            "achievements": [],
            "technologies": ["Python"],
        }
    ],
    "additional_competitive_non_work_achievements": [],
    "skills": [{"name": "Python", "category": "programming_language"}],
    "languages": [],
}
