import asyncio
from collections.abc import Callable
from uuid import UUID

import pytest
from shared_models.interview import InterviewLanguage, InterviewLevel

from platform_core.training.adapters.catalogue_files import read_catalogue
from platform_core.training.adapters.unit_of_work import TrainingUnitOfWork
from platform_core.training.application.catalogue import LoadCatalogue
from platform_core.training.application.content import CatalogueFile
from platform_core.training.public import (
    TemplateArchivedError,
    TemplateChoiceFixedError,
    TemplateChoiceRequiredError,
    TemplateVersionNotFoundError,
    get_published_version,
)
from tests.integration_tests.training.conftest import Training

type UnitOfWork = Callable[[], TrainingUnitOfWork]


async def stored(training: Training) -> list[tuple[str, int]]:
    rows = await training.identity.query(
        "SELECT t.catalogue_key, v.number FROM training_templates t"
        " JOIN training_template_versions v ON v.template_id = t.id ORDER BY 1, 2"
    )
    return [tuple(row) for row in rows]


async def test_parallel_and_repeated_loads_add_every_template_once(
    training: Training, unit_of_work: UnitOfWork
) -> None:
    await asyncio.gather(*(LoadCatalogue(unit_of_work, read_catalogue)() for _ in range(3)))
    await LoadCatalogue(unit_of_work, read_catalogue)()
    assert await stored(training) == sorted((file.key, file.version) for file in read_catalogue())


async def test_only_a_higher_version_changes_the_catalogue(
    training: Training, catalogue: None, unit_of_work: UnitOfWork, caplog: pytest.LogCaptureFixture
) -> None:
    file = read_catalogue()[0]
    changed = file.template.model_copy(update={"question_count": 12})

    async def load(version: int) -> None:
        await LoadCatalogue(unit_of_work, lambda: [CatalogueFile(key=file.key, version=version, template=changed)])()

    await load(file.version)
    assert file.key in caplog.text
    assert [item for item in await stored(training) if item[0] == file.key] == [(file.key, 1)]
    await load(2)
    # An instance of the previous release starts later.
    await LoadCatalogue(unit_of_work, read_catalogue)()
    assert [item for item in await stored(training) if item[0] == file.key] == [(file.key, 1), (file.key, 2)]
    async with unit_of_work() as uow:
        [entry] = [item for item in await uow.catalogue.find() if item.key == file.key]
    assert (entry.current.number, entry.current.content.question_count) == (2, 12)


async def test_everybody_sees_the_catalogue_without_the_expectations(training: Training, catalogue: None) -> None:
    owner, stranger = await training.person("alice"), await training.person("boris")
    acme = await training.organization(owner)
    member = await training.join(acme, owner, "robin")
    url = f"/workspaces/{acme}/training-catalogue"
    response = await member.request("GET", url, params={"language": "ru"})
    assert response.status_code == 200, response.text
    assert len(response.json()) == len(read_catalogue())
    [backend] = [item for item in response.json() if item["key"] == "backend_developer"]
    assert backend["title"] == "Backend-разработчик"
    assert backend["levels"] == ["junior", "middle", "senior"]
    assert set(backend["topics"][0]) == {"id", "skill", "required", "weight"}
    assert (await stranger.request("GET", url)).status_code == 404
    # A system template has no address among the templates of the organization.
    own = await owner.request("GET", f"/workspaces/{acme}/training-templates/{backend['id']}")
    assert own.status_code == 404


async def test_interview_reads_a_system_version(training: Training, catalogue: None, unit_of_work: UnitOfWork) -> None:
    owner = await training.person("alice")
    acme = await training.organization(owner)
    [item, *_] = (await owner.request("GET", f"/workspaces/{acme}/training-catalogue")).json()
    version_id = UUID(item["version_id"])
    async with unit_of_work() as uow:
        found = await get_published_version(
            version_id, UUID(acme), uow, level=InterviewLevel.SENIOR, language=InterviewLanguage.RU
        )
        assert (found.id, found.is_system, found.number) == (version_id, True, 1)
        assert (found.snapshot.level, found.snapshot.language) == ("senior", "ru")
        with pytest.raises(TemplateChoiceRequiredError):
            await get_published_version(version_id, UUID(acme), uow, level=InterviewLevel.SENIOR)


async def test_interview_reads_a_version_of_its_organization(training: Training, unit_of_work: UnitOfWork) -> None:
    owner, stranger = await training.person("alice"), await training.person("boris")
    acme, other = await training.organization(owner), await training.organization(stranger, "Other")
    template = await training.create(acme, owner)
    version_id = UUID((await training.publish(acme, owner, template))["id"])
    async with unit_of_work() as uow:
        found = await get_published_version(version_id, UUID(acme), uow)
        assert (found.title, found.is_system, found.snapshot.duration_minutes) == ("Backend basics", False, 45)
        with pytest.raises(TemplateChoiceFixedError):
            await get_published_version(version_id, UUID(acme), uow, level=InterviewLevel.SENIOR)
        with pytest.raises(TemplateVersionNotFoundError):
            await get_published_version(version_id, UUID(other), uow)
    await owner.request("POST", f"/workspaces/{acme}/training-templates/{template}/archive")
    async with unit_of_work() as uow:
        with pytest.raises(TemplateArchivedError):
            await get_published_version(version_id, UUID(acme), uow)
