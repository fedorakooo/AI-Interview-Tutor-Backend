from uuid import uuid4

import pytest
from shared_models.assessment.contracts import AssessmentTemplateSnapshot, TemplateStatus, VacancyStatus
from src.domain.entities.vacancy import AssessmentTemplate, Vacancy
from src.infrastructure.postgres.repositories.vacancy_repository import VacancyPostgresRepository
from src.infrastructure.postgres.schemas.vacancy import AssessmentTemplateORM, VacancyORM


class RecordingSession:
    """Session stub that keeps the objects written by each flush."""

    def __init__(self) -> None:
        self._pending: list[type] = []
        self.flushes: list[list[type]] = []

    def add(self, orm: object) -> None:
        self._pending.append(type(orm))

    def add_all(self, orms: list[object]) -> None:
        self._pending.extend(type(orm) for orm in orms)

    async def flush(self) -> None:
        self.flushes.append(self._pending)
        self._pending = []

    async def refresh(self, orm: object) -> None:
        pass


@pytest.mark.asyncio
async def test_create_writes_vacancy_before_the_template_that_references_it():
    vacancy = Vacancy(
        id=uuid4(),
        organization_id=uuid4(),
        title="Backend Developer",
        job_description="Build services",
        seniority="middle",
        language="en",
        status=VacancyStatus.DRAFT,
        created_by=uuid4(),
    )
    template = AssessmentTemplate(
        id=uuid4(),
        vacancy_id=vacancy.id,
        version=1,
        snapshot=AssessmentTemplateSnapshot(
            mode="technical",
            question_count=5,
            duration_minutes=30,
            attempt_limit=1,
            criteria=[{"skill": "Python", "required": True, "weight": 100, "expected_level": "middle"}],
        ),
        status=TemplateStatus.DRAFT,
        created_by=vacancy.created_by,
    )
    session = RecordingSession()

    await VacancyPostgresRepository(session).create(vacancy, template)

    assert session.flushes == [[VacancyORM], [AssessmentTemplateORM]]
