"""Check the control set against the configured models. It costs money, so no test suite runs it.

Run from apps/interview-runtime with a provider key: python -m tests.live.check_answer_leaks
"""

import asyncio
from dataclasses import replace

from ai_providers import AiModels
from src.agents.hint_writer.agent import HintWriter
from src.agents.interviewer.agent import InterviewerAgent
from src.config import settings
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

RUNS = 3


async def write_hint(item: ControlQuestion) -> str:
    models = AiModels(settings.interview_hint_models, settings.ai_provider_settings)
    return await HintWriter(models).write(HintRequest(item.language, item.skill, "middle", item.question))


async def reply_after_skip(item: ControlQuestion) -> str:
    template = replace(build_template(CvPolicy.REQUIRED), language=item.language)
    focus = replace(template.criteria[0], skill=item.skill)
    request = InterviewerRequest(
        template=template,
        action=AskFocus(focus.id, MessageKind.FOLLOW_UP),
        focus=focus,
        coverage=FocusCoverage(focus_id=focus.id),
        transcript=(
            MessageRecord(seq=2, role="interviewer", text=item.question, kind=MessageKind.QUESTION, focus_id=focus.id),
            MessageRecord(seq=3, role="candidate", text=LocalizedText.skip(item.language), is_skipped=True),
        ),
    )
    models = AiModels(settings.interview_interviewer_models, settings.ai_provider_settings)
    return "".join([delta async for delta in InterviewerAgent(models).stream_message(request)])


async def question_with_guidance(item: ControlQuestion) -> str:
    """The guidance is the reference answer here, which is worse than what a template should have."""
    template = replace(build_template(CvPolicy.REQUIRED), language=item.language)
    focus = replace(template.criteria[0], skill=item.skill, must_cover=(), guidance=f"Expect: {item.reference_answer}")
    request = InterviewerRequest(
        template=template,
        action=AskFocus(focus.id, MessageKind.QUESTION),
        focus=focus,
        coverage=FocusCoverage(focus_id=focus.id),
        transcript=(),
    )
    models = AiModels(settings.interview_interviewer_models, settings.ai_provider_settings)
    return "".join([delta async for delta in InterviewerAgent(models).stream_message(request)])


async def main() -> int:
    leaks = 0
    for item in CONTROL_SET:
        for name, write in (
            ("hint", write_hint),
            ("reply after a skip", reply_after_skip),
            ("question with guidance", question_with_guidance),
        ):
            for _ in range(RUNS):
                text = await write(item)
                is_leak = AnswerLeakDetector.has_leak(text, [item.reference_answer])
                leaks += is_leak
                # A paraphrase is not found by words, so a person has to read the texts as well.
                print(f"{'LEAK' if is_leak else 'ok'} | {name} | {item.question}\n    {text}")
    print(f"Leaks: {leaks}")
    return int(leaks > 0)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
