from dataclasses import replace

import pytest
from ai_providers.testing import FakeAiModels
from src.agents.hint_writer.agent import HintWriter
from src.agents.interviewer.prompts import render_interviewer_context
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.message_kind import MessageKind
from src.domain.services.answer_leak_detector import AnswerLeakDetector
from src.domain.services.localized_text import LocalizedText
from src.domain.value_objects.ask_focus import AskFocus
from src.domain.value_objects.focus_coverage import FocusCoverage
from src.domain.value_objects.hint_request import HintRequest
from src.domain.value_objects.interviewer_request import InterviewerRequest
from src.domain.value_objects.message_record import MessageRecord

from tests.fakes.builders import build_template
from tests.fakes.control_set import CONTROL_SET, ControlQuestion

TEMPLATE = build_template(CvPolicy.REQUIRED)


@pytest.mark.parametrize("item", CONTROL_SET, ids=lambda item: item.question[:30])
async def test_hint_is_written_from_the_question_only(item: ControlQuestion) -> None:
    models = FakeAiModels(["  Look at the plan first. "])
    request = HintRequest(item.language, item.skill, "middle", item.question, "turn-1")

    hint = await HintWriter(models).write(request)

    assert hint == "Look at the plan first."
    assert item.question in models.prompts[0]
    assert not AnswerLeakDetector.has_leak(models.prompts[0], [item.reference_answer])
    assert [(call.agent, call.operation_id) for call in models.recorder.calls] == [("hint_writer", "turn-1")]


@pytest.mark.parametrize("item", CONTROL_SET, ids=lambda item: item.question[:30])
def test_reply_after_a_skip_is_written_without_the_answer(item: ControlQuestion) -> None:
    focus = TEMPLATE.focus_by_id("databases")
    custom = replace(
        TEMPLATE.custom_questions[0], focus_id=focus.id, text=item.question, reference_answer=item.reference_answer
    )
    transcript = (
        MessageRecord(seq=2, role="interviewer", text=item.question, kind=MessageKind.QUESTION, focus_id=focus.id),
        MessageRecord(seq=3, role="candidate", text=LocalizedText.skip(item.language), is_skipped=True),
    )

    context = render_interviewer_context(
        InterviewerRequest(
            template=replace(TEMPLATE, custom_questions=(custom,)),
            action=AskFocus(focus.id, MessageKind.FOLLOW_UP),
            focus=focus,
            coverage=FocusCoverage(focus_id=focus.id),
            transcript=transcript,
        )
    )

    assert "do not explain it" in context
    assert not AnswerLeakDetector.has_leak(context, [item.reference_answer])


def test_reply_to_an_ordinary_answer_does_not_mention_a_skip() -> None:
    focus = TEMPLATE.focus_by_id("databases")

    context = render_interviewer_context(
        InterviewerRequest(
            template=TEMPLATE,
            action=AskFocus(focus.id, MessageKind.FOLLOW_UP),
            focus=focus,
            transcript=(MessageRecord(seq=3, role="candidate", text="I use EXPLAIN"),),
        )
    )

    assert "skipped" not in context
