from datetime import UTC, datetime
from uuid import uuid4

import pytest

from platform_core.training.domain.errors import (
    DraftNotReviewedError,
    TemplateArchivedError,
    TemplateDraftNotFoundError,
)
from platform_core.training.domain.template import OrganizationTemplate, TemplateStatus
from platform_core.training.domain.weights import choose_required, share_weights

NOW = datetime(2026, 1, 1, tzinfo=UTC)
USER = uuid4()


def create_template(*, draft_needs_review: bool = False) -> OrganizationTemplate[str]:
    return OrganizationTemplate(
        workspace_id=uuid4(),
        created_by=USER,
        created_at=NOW,
        updated_at=NOW,
        draft="first",
        draft_needs_review=draft_needs_review,
    )


def test_every_publication_adds_the_next_version() -> None:
    template = create_template()
    assert template.status == TemplateStatus.DRAFT
    first = template.publish(USER, NOW)
    template.save_draft("second", NOW)
    second = template.publish(USER, NOW)
    assert [(item.number, item.content, item.published_by) for item in (first, second)] == [
        (1, "first", USER),
        (2, "second", USER),
    ]
    assert first.template_id == second.template_id == template.id and first.id != second.id
    assert template.status == TemplateStatus.PUBLISHED


def test_published_template_has_nothing_to_publish_again() -> None:
    template = create_template()
    template.publish(USER, NOW)
    with pytest.raises(TemplateDraftNotFoundError):
        template.publish(USER, NOW)
    assert template.latest_version == 1


def test_generated_draft_must_be_saved_by_a_person_first() -> None:
    template = create_template(draft_needs_review=True)
    with pytest.raises(DraftNotReviewedError):
        template.publish(USER, NOW)
    template.save_draft("checked", NOW)
    assert template.publish(USER, NOW).content == "checked"


def test_archived_template_cannot_change() -> None:
    template = create_template()
    assert template.archive(NOW) is True
    assert template.archive(NOW) is False
    assert template.status == TemplateStatus.ARCHIVED
    with pytest.raises(TemplateArchivedError):
        template.save_draft("second", NOW)
    with pytest.raises(TemplateArchivedError):
        template.publish(USER, NOW)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ([1], [100]),
        ([1, 1, 1], [34, 33, 33]),
        ([30, 30, 40], [30, 30, 40]),
        ([0, -5, 2], [25, 25, 50]),
        ([10_000, 1, 1], [98, 1, 1]),
        ([1, 1, 1000, 1, 1, 1, 1, 1, 1, 1], [1, 1, 91, 1, 1, 1, 1, 1, 1, 1]),
    ],
)
def test_weights_total_100_and_every_topic_counts(raw: list[int], expected: list[int]) -> None:
    assert share_weights(raw) == expected


@pytest.mark.parametrize(
    ("required", "expected"),
    [
        ([False, False, False], [False, True, False]),
        ([True, False, False], [True, False, False]),
        ([True, True, True], [True, True, True]),
    ],
)
def test_heaviest_topic_is_required_only_when_none_is_marked(required: list[bool], expected: list[bool]) -> None:
    assert choose_required(required, [20, 40, 40]) == expected
