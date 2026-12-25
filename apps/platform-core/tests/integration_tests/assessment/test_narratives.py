"""What other modules can read and check of the content of a report."""

from collections.abc import Sequence
from uuid import UUID, uuid4

import pytest

from platform_core.assessment.adapters.interview_results import RuntimeInterviewResults
from platform_core.assessment.application.personal_words import PersonalWords
from platform_core.assessment.public import (
    ReportNarrative,
    RuntimeUnavailableError,
    Verdict,
    find_report_narratives,
)
from tests.integration_tests.assessment.conftest import STRONG, Reports
from tests.integration_tests.training.test_sessions import CHOICE

SPOKEN = "Private answer 0 about testing, said in full"


async def narratives(reports: Reports, *session_ids: str) -> dict[UUID, ReportNarrative]:
    async with reports.reports_unit_of_work() as uow:
        return await find_report_narratives([UUID(item) for item in session_ids], uow)


def personal_words(reports: Reports) -> PersonalWords:
    client = reports.runtime.client(base_url="http://runtime")
    return PersonalWords(reports.reports_unit_of_work, RuntimeInterviewResults(client))


async def has_words(reports: Reports, text: str, session_ids: Sequence[str]) -> bool:
    return await personal_words(reports).are_in(text, [UUID(item) for item in session_ids])


async def test_narrative_has_the_texts_and_no_words_of_the_person(reports: Reports) -> None:
    robin = await reports.person("robin")
    session_id = await reports.finished_report(robin)

    found = (await narratives(reports, session_id, str(uuid4())))[UUID(session_id)]

    assert (found.is_partial, found.summary) == (False, "A clear summary.")
    assert {item.verdict for item in found.topics} == {Verdict.STRONG}
    assert {item.explanation for item in found.topics} == {"A clear explanation."}
    assert all(item.covered for item in found.topics)
    assert "Private answer" not in str([found.summary, *(vars(item) for item in found.topics)])
    assert "clear" not in repr(found)


async def test_text_that_quotes_the_person_is_left_out(reports: Reports) -> None:
    robin = await reports.person("robin")
    session_id = await reports.report(robin)
    await reports.deliver(await reports.texts(session_id, 'You said "Private answer 0 about testing".'))

    found = (await narratives(reports, session_id))[UUID(session_id)]

    assert found.summary is None
    assert {item.improvement for item in found.topics} == {"Read more."}


async def test_unfinished_report_has_no_narrative(reports: Reports) -> None:
    waiting = await reports.report(await reports.person("robin"))
    assert await narratives(reports, waiting) == {}


async def test_text_is_compared_with_the_whole_answers(reports: Reports) -> None:
    session_id = await reports.finished_report(await reports.person("robin"))

    # The second half of the answer is in the transcript and in no quote of the report.
    assert await has_words(reports, "Robin gave an answer about testing, said in full.", [session_id]) is False
    assert await has_words(reports, "answer 0 about TESTING said, in full", [session_id])
    assert not await has_words(reports, "Testing is a strong side.", [session_id])
    assert not await has_words(reports, SPOKEN, [])


async def test_text_names_no_employer_from_the_cv(reports: Reports) -> None:
    robin = await reports.person("robin")
    personal = await reports.personal(robin)
    cv_id = await reports.add_cv(personal, robin)
    await reports.accept(robin)
    version = await reports.system_version(personal, robin)
    session_id = await reports.started(personal, robin, version, cv_id=cv_id, **CHOICE)
    await reports.conduct(session_id, STRONG)

    assert await has_words(reports, "Learned it at northwind.", [session_id])
    assert not await has_words(reports, "PostgreSQL is a strong side.", [session_id])


async def test_text_that_cannot_be_compared_is_an_error(reports: Reports) -> None:
    session_id = await reports.finished_report(await reports.person("robin"))
    reports.runtime.results.clear()
    with pytest.raises(RuntimeUnavailableError):
        await has_words(reports, "Testing is a strong side.", [session_id])
    reports.runtime.is_down = True
    with pytest.raises(RuntimeUnavailableError):
        await has_words(reports, "Testing is a strong side.", [session_id])
