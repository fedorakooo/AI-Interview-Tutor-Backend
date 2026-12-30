from dataclasses import replace
from uuid import uuid4

import pytest
from src.application.dtos.hint_message import HintMessage
from src.application.dtos.message_completed import MessageCompleted
from src.application.dtos.transcript_entry import TranscriptEntry
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.evidence_level import EvidenceLevel
from src.domain.events.hint_given import HintGiven
from src.domain.exceptions.session_errors import HintUnavailableError, NoPendingQuestionError, TurnConflictError
from src.domain.services.localized_text import FALLBACK_HINTS, SKIP_TEXTS

from tests.fakes.builders import build_context
from tests.fakes.harness import TEST_CV, Harness

KINDS = ["personal", "corporate"]


@pytest.mark.parametrize("kind", KINDS)
async def test_hint_is_stored_and_marks_only_the_next_answer(kind: str) -> None:
    harness = Harness(kind=kind)
    await harness.open()

    [hint] = await harness.hint()
    await harness.answer("an answer with help")
    await harness.answer("an answer without help")

    state = await harness.state()
    assert isinstance(hint, HintMessage) and hint.text == harness.hint_writer.text
    assert [item.is_assisted for item in state.evidence] == [True, False]
    assert state.hinted_questions == {state.evidence[0].question_seq}


async def test_hint_does_not_start_the_interview() -> None:
    harness = Harness(kind="personal")
    await harness.open()

    await harness.hint()

    assert harness.core_events == []
    assert not (await harness.state()).has_answers


async def test_one_question_has_one_hint() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    turn_id = uuid4()

    hints = [*await harness.hint(turn_id), *await harness.hint(turn_id), *await harness.hint()]

    assert hints == [hints[0]] * 3
    assert len(harness.hint_writer.requests) == 1
    assert sum(isinstance(event, HintGiven) for event in harness.journal.events[harness.session_id]) == 1


async def test_repeated_hint_of_an_earlier_question_is_the_same() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    turn_id = uuid4()
    first = await harness.hint(turn_id)
    await harness.answer()

    assert await harness.hint(turn_id) == first


async def test_failed_hint_stores_nothing_and_can_be_asked_again() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    harness.hint_writer.fail = True
    turn_id = uuid4()

    with pytest.raises(RuntimeError):
        await harness.hint(turn_id)
    assert (await harness.state()).hinted_questions == set()

    harness.hint_writer.fail = False
    assert await harness.hint(turn_id)


async def test_intro_has_no_hint() -> None:
    harness = Harness(CvPolicy.NONE, cv=None, kind="personal")
    await harness.open()

    with pytest.raises(HintUnavailableError):
        await harness.hint()


async def test_hint_before_the_first_question_is_refused() -> None:
    with pytest.raises(NoPendingQuestionError):
        await Harness(kind="personal").hint()


async def test_hint_comes_back_after_a_reconnect() -> None:
    harness = Harness(kind="personal")
    question = (await harness.open())[-1]
    [hint] = await harness.hint()
    await harness.reconnect()

    assert await harness.open(last_event_id=question.event_id) == [hint]


async def test_hint_writer_never_gets_the_reference_answer_and_a_leak_is_replaced() -> None:
    context = build_context(CvPolicy.REQUIRED, "personal", TEST_CV)
    reference = context.template.custom_questions[0].reference_answer
    assert reference
    harness = Harness(context=context, kind="personal")
    harness.hint_writer.text = f"Well: {reference.upper()}"
    await harness.open()

    [hint] = await harness.hint()

    [request] = harness.hint_writer.requests
    focus = context.template.focus_by_id(context.template.custom_questions[0].focus_id)
    secrets = {reference, *focus.strong_signals, *focus.weak_signals, *focus.must_cover}
    assert not any(secret in str(request) for secret in secrets)
    assert hint.text == FALLBACK_HINTS["en"]


@pytest.mark.parametrize("kind", KINDS)
async def test_skip_gives_one_weak_evidence_without_an_evaluation_and_moves_on(kind: str) -> None:
    harness = Harness(kind=kind)
    await harness.open()
    turn_id = uuid4()

    first = await harness.skip(turn_id)
    second = await harness.skip(turn_id)

    state = await harness.state()
    [evidence] = state.evidence
    assert evidence.level == EvidenceLevel.WEAK
    assert evidence.quotes[0].text == SKIP_TEXTS["en"]
    assert harness.evaluator.requests == []
    assert isinstance(first[-1], MessageCompleted) and second == [first[-1]]
    assert harness.interviewer.requests[-1].transcript[-1].is_skipped
    assert len(harness.interviewer.requests) == 2


async def test_hint_for_the_next_topic_cannot_reveal_the_skipped_answer() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    skipped = harness.interviewer.requests[-1].focus
    await harness.skip()
    assert skipped and harness.interviewer.requests[-1].focus != skipped
    reference = next(q.reference_answer for q in harness.context.template.custom_questions if q.focus_id == skipped.id)
    assert reference
    harness.hint_writer.text = reference
    [hint] = await harness.hint()
    assert hint.text == FALLBACK_HINTS["en"]


async def test_fallback_does_not_repeat_a_short_answer_in_the_next_skill_name() -> None:
    context = build_context(CvPolicy.REQUIRED, "personal", TEST_CV)
    template = context.template
    answer = "PostgreSQL"
    skipped = replace(template.custom_questions[0], reference_answer=answer)
    criteria = tuple(replace(focus, skill=f"{answer} indexing") for focus in template.criteria)
    template = replace(template, criteria=criteria, custom_questions=(skipped,))
    harness = Harness(context=replace(context, template=template))
    await harness.open()
    harness.interviewer.chunks = (answer,)
    outputs = await harness.skip()
    assert answer not in outputs[-1].text
    assert outputs[-1].text.endswith("?")


async def test_safe_reply_after_skip_is_preserved() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    harness.interviewer.chunks = ("How would you ", "measure latency?")
    outputs = await harness.skip()
    assert outputs[-1].text == "How would you measure latency?"
    assert (await harness.state()).messages[outputs[-1].seq].text == outputs[-1].text


async def test_skip_protects_the_closing_message_too() -> None:
    context = build_context(CvPolicy.REQUIRED, "personal", TEST_CV)
    reference = context.template.custom_questions[0].reference_answer
    assert reference
    harness = Harness(context=replace(context, template=replace(context.template, question_count=1)))
    await harness.open()
    harness.interviewer.chunks = (reference[:8], reference[8:])
    outputs = await harness.skip()
    assert reference not in str(outputs)
    assert reference not in (await harness.state()).messages[outputs[-2].seq].text
    assert (await harness.state()).completion_reason is not None


async def test_skip_as_the_first_answer_starts_the_interview() -> None:
    harness = Harness(kind="personal")
    await harness.open()

    await harness.skip()
    await harness.answer()

    assert harness.core_events == ["InterviewStarted"]


async def test_skip_after_a_hint_is_marked_too() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    await harness.hint()

    await harness.skip()

    [evidence] = (await harness.state()).evidence
    assert (evidence.level, evidence.is_assisted) == (EvidenceLevel.WEAK, True)


async def test_skipped_intro_gives_no_evidence() -> None:
    harness = Harness(CvPolicy.NONE, cv=None, kind="personal")
    await harness.open()

    await harness.skip()

    assert (await harness.state()).evidence == []


async def test_every_question_can_be_skipped() -> None:
    harness = Harness(kind="personal")
    await harness.open()

    while (await harness.state()).completion_reason is None:
        await harness.skip()

    state = await harness.state()
    assert {item.level for item in state.evidence} == {EvidenceLevel.WEAK}
    assert len(state.evidence) == state.questions_asked


async def test_skip_is_a_message_of_the_person_in_the_language_of_the_interview() -> None:
    context = build_context(CvPolicy.REQUIRED, "personal", TEST_CV)
    context = replace(context, language="ru", template=replace(context.template, language="ru"))
    harness = Harness(context=context, kind="personal")
    question = (await harness.open())[-1]
    await harness.skip()

    entries = await harness.open(last_event_id=question.event_id)

    assert isinstance(entries[0], TranscriptEntry)
    assert (entries[0].role, entries[0].text) == ("candidate", SKIP_TEXTS["ru"])


async def test_turn_id_of_one_command_cannot_be_used_for_another() -> None:
    harness = Harness(kind="personal")
    await harness.open()
    hint_id, answer_id, skip_id = uuid4(), uuid4(), uuid4()
    await harness.hint(hint_id)
    await harness.answer("an answer", answer_id)
    await harness.skip(skip_id)

    for conflict in (
        harness.answer("an answer", hint_id),
        harness.skip(hint_id),
        harness.skip(answer_id),
        harness.hint(answer_id),
        harness.hint(skip_id),
        harness.answer(SKIP_TEXTS["en"], skip_id),
    ):
        with pytest.raises(TurnConflictError):
            await conflict
