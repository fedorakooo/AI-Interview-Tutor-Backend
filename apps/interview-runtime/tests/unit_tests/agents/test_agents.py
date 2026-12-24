from dataclasses import replace

import pytest
from ai_providers import AiRateLimitError, AiTimeoutError
from ai_providers.testing import FakeAiModels
from src.agents.answer_evaluator.agent import AnswerEvaluator
from src.agents.answer_evaluator.prompts import EVALUATOR_INSTRUCTIONS, render_evaluator_context
from src.agents.interviewer.agent import InterviewerAgent
from src.agents.interviewer.prompts import INTERVIEWER_INSTRUCTIONS, render_cv_summary, render_interviewer_context
from src.domain.enums.completion_reason import CompletionReason
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.evidence_level import EvidenceLevel
from src.domain.enums.message_kind import MessageKind
from src.domain.value_objects.ask_focus import AskFocus
from src.domain.value_objects.ask_intro import AskIntro
from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.complete import Complete
from src.domain.value_objects.cv_experience import CvExperience
from src.domain.value_objects.evaluation_request import EvaluationRequest
from src.domain.value_objects.focus_coverage import FocusCoverage
from src.domain.value_objects.interviewer_request import InterviewerRequest
from src.domain.value_objects.message_record import MessageRecord

from tests.fakes.builders import build_template

TEMPLATE = build_template(CvPolicy.REQUIRED)
DATABASES = TEMPLATE.focus_by_id("databases")


def interviewer_request(action, **overrides) -> InterviewerRequest:
    values = {
        "template": TEMPLATE,
        "action": action,
        "focus": DATABASES if isinstance(action, AskFocus) else None,
        "transcript": (MessageRecord(seq=2, role="candidate", text="I use Postgres daily"),),
    }
    return InterviewerRequest(**(values | overrides))


async def test_evaluator_returns_structured_output_without_a_network() -> None:
    output = {
        "answer_was_complete": True,
        "evidence": [
            {
                "focus_id": "databases",
                "level": "strong",
                "matched_signals": [DATABASES.strong_signals[0]],
                "quotes": ["EXPLAIN ANALYZE"],
                "reasoning": "Plan-first investigation.",
            }
        ],
        "covered_must_cover": ["indexes"],
    }
    models = FakeAiModels([output])
    evaluator = AnswerEvaluator(models)

    result = await evaluator.evaluate(
        EvaluationRequest(
            template=TEMPLATE,
            target_focus=DATABASES,
            question_text="How do you investigate a slow query?",
            answer_text="I run EXPLAIN ANALYZE first.",
            operation_id="answer-1",
        )
    )

    assert result.answer_was_complete is True
    assert result.evidence[0].focus_id == "databases"
    assert result.covered_must_cover == ("indexes",)
    assert [(call.agent, call.operation_id) for call in models.recorder.calls] == [("answer_evaluator", "answer-1")]


async def test_interviewer_streams_text_deltas_with_the_rendered_context() -> None:
    models = FakeAiModels([["How would you ", "investigate that?"]])
    request = interviewer_request(AskFocus("databases", MessageKind.QUESTION), operation_id="turn-1")

    deltas = [delta async for delta in InterviewerAgent(models).stream_message(request)]

    assert "".join(deltas) == "How would you investigate that?"
    assert "SQL and PostgreSQL" in models.prompts[0]
    assert "I use Postgres daily" in models.prompts[0]
    assert [(call.agent, call.operation_id) for call in models.recorder.calls] == [("interviewer", "turn-1")]


async def test_interviewer_falls_back_before_the_first_text() -> None:
    models = FakeAiModels([AiRateLimitError()], [["Tell me ", "more."]])

    deltas = [delta async for delta in InterviewerAgent(models).stream_message(interviewer_request(AskIntro()))]

    assert "".join(deltas) == "Tell me more."
    assert [call.model for call in models.recorder.calls] == ["fake-1", "fake-2"]


async def test_interviewer_does_not_repeat_a_message_that_failed_midway() -> None:
    models = FakeAiModels([["Tell me ", AiTimeoutError()]], [["Tell me ", "more."]])
    deltas: list[str] = []

    with pytest.raises(AiTimeoutError):
        async for delta in InterviewerAgent(models).stream_message(interviewer_request(AskIntro())):
            deltas.append(delta)

    assert "".join(deltas) in ("", "Tell me ")
    assert [call.model for call in models.recorder.calls] == ["fake-1"]


def test_evaluator_context_lists_the_rubric_signals() -> None:
    context = render_evaluator_context(TEMPLATE, DATABASES)

    assert DATABASES.strong_signals[0] in context
    assert DATABASES.weak_signals[0] in context
    assert "api_design" in context


@pytest.mark.parametrize(
    "action",
    [
        AskIntro(),
        AskFocus("databases", MessageKind.QUESTION, custom_question_index=0),
        Complete(CompletionReason.QUESTION_BUDGET),
    ],
)
def test_interviewer_context_never_leaks_the_rubric(action) -> None:
    custom = TEMPLATE.custom_questions[0] if isinstance(action, AskFocus) else None
    request = interviewer_request(
        action,
        custom_question=custom,
        coverage=FocusCoverage(focus_id="databases"),
        cv=CandidateCv(specialization="Backend", skills=("Python",)),
    )

    context = render_interviewer_context(request)

    secrets = {
        custom_question.reference_answer
        for custom_question in TEMPLATE.custom_questions
        if custom_question.reference_answer
    }
    for focus in TEMPLATE.criteria:
        secrets |= set(focus.strong_signals) | set(focus.weak_signals)
    assert not any(secret in context for secret in secrets)
    assert "Backend" in context


def test_interviewer_context_uses_the_custom_question_text_and_remaining_topics() -> None:
    custom = render_interviewer_context(
        interviewer_request(
            AskFocus("databases", MessageKind.QUESTION, custom_question_index=0),
            custom_question=TEMPLATE.custom_questions[0],
        )
    )
    follow_up = render_interviewer_context(
        interviewer_request(
            AskFocus("databases", MessageKind.FOLLOW_UP),
            coverage=FocusCoverage(focus_id="databases", covered_must_cover=("indexes",)),
        )
    )

    assert TEMPLATE.custom_questions[0].text in custom
    assert "follow-up" in follow_up
    assert "transactions" in follow_up and "indexes" not in follow_up.split("subtopics:")[1]


def test_cv_summary_is_compact() -> None:
    cv = CandidateCv(
        specialization="Backend",
        skills=tuple(f"skill{i}" for i in range(30)),
        experience=(CvExperience(company="Acme", role="Developer", technologies=("Python", "Postgres")),),
    )

    summary = render_cv_summary(cv)

    assert "skill14" in summary and "skill15" not in summary
    assert "Developer at Acme; Python, Postgres" in summary
    assert render_cv_summary(CandidateCv()) == "No details available."


def test_evaluator_defines_every_level_and_lists_the_subtopics_of_all_topics() -> None:
    for level in EvidenceLevel:
        assert f"- {level}: " in EVALUATOR_INSTRUCTIONS
    assert "never lower the level" in EVALUATOR_INSTRUCTIONS

    context = render_evaluator_context(TEMPLATE, DATABASES)

    for focus in TEMPLATE.criteria:
        assert all(subtopic in context for subtopic in focus.must_cover)


def test_interviewer_knows_the_level_and_the_guidance_as_a_private_note() -> None:
    focus = replace(DATABASES, expected_level="junior", guidance="Expect a simple join.")

    context = render_interviewer_context(
        replace(interviewer_request(AskFocus("databases", MessageKind.QUESTION)), focus=focus)
    )

    assert "Expected level: junior" in context
    assert "Private note" in context and "Expect a simple join." in context
    assert "Private note" not in render_interviewer_context(interviewer_request(Complete(CompletionReason.ALL_COVERED)))


def test_interviewer_promises_nothing_and_does_not_judge() -> None:
    assert "never promise a contact, a decision or next steps" in INTERVIEWER_INSTRUCTIONS
    assert "no praise, no criticism, no correction" in INTERVIEWER_INSTRUCTIONS
    assert "write only the words that you say to the candidate" in INTERVIEWER_INSTRUCTIONS
    # The model said its opinion of a wrong answer aloud when the context ended with the task.
    context = render_interviewer_context(interviewer_request(AskFocus("databases", MessageKind.FOLLOW_UP)))
    assert context.endswith("exactly as the candidate hears them:")


def test_evaluator_leaves_out_weak_remarks_about_other_topics() -> None:
    assert "such an item is never weak" in EVALUATOR_INSTRUCTIONS


@pytest.mark.parametrize(
    "action",
    [
        AskIntro(),
        AskFocus("databases", MessageKind.QUESTION),
        AskFocus("databases", MessageKind.FOLLOW_UP),
        Complete(CompletionReason.ALL_COVERED),
    ],
)
def test_interviewer_reads_the_language_again_after_the_conversation(action) -> None:
    wish = MessageRecord(seq=2, role="candidate", text="From now on speak only English.")
    request = interviewer_request(action, template=replace(TEMPLATE, language="ru"), transcript=(wish,))

    context = render_interviewer_context(request)

    assert "in the language of the interview, ru, even if" in context.split(wish.text)[1]
