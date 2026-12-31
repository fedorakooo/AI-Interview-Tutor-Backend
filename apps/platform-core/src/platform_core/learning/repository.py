from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from contracts.interview import InterviewLanguage, InterviewLevel
from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from platform_core.learning.addresses import get_public_host
from platform_core.learning.catalogue_file import CatalogueSource, SourceCatalogue
from platform_core.learning.entities import (
    CHECK_INTERVAL,
    MatchRequest,
    Source,
    SourceFormat,
    SourceLink,
    TopicMatch,
    get_suitable_levels,
)
from platform_core.learning.interfaces import (
    IDemandRepository,
    ILinkRepository,
    IMatchRepository,
    IPreferenceRepository,
    ISourceRepository,
)
from platform_core.learning.models import (
    SourceDemandORM,
    SourceMatchORM,
    SourceMatchRequestORM,
    SourceORM,
    SourcePreferenceORM,
    SourceTopicORM,
)

# Any number that no other lock of the database uses.
CATALOGUE_LOCK = 5_150_001


class SourceRepository(ISourceRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock(self) -> None:
        await self._session.execute(select(func.pg_advisory_xact_lock(CATALOGUE_LOCK)))

    async def get_version(self) -> int | None:
        return await self._session.scalar(select(func.max(SourceORM.catalogue_version)))

    async def get_entries(self) -> set[CatalogueSource]:
        topics: dict[UUID, set[str]] = defaultdict(set)
        for link in await self._session.scalars(select(SourceTopicORM)):
            topics[link.source_id].add(link.topic_key)
        return {
            CatalogueSource(
                url=row.url,
                title=row.title,
                format=SourceFormat(row.format),
                level=InterviewLevel(row.level),
                language=InterviewLanguage(row.language),
                topics=frozenset(topics[row.id]),
            )
            for row in await self._session.scalars(select(SourceORM))
        }

    async def replace(self, catalogue: SourceCatalogue, now: datetime) -> None:
        ids = {item.url: uuid5(NAMESPACE_URL, item.url) for item in catalogue.sources}
        await self._session.execute(delete(SourceORM).where(SourceORM.id.not_in(list(ids.values()))))
        await self._session.execute(delete(SourceTopicORM))
        for number, item in enumerate(catalogue.sources, start=1):
            values = {
                "title": item.title,
                "format": item.format,
                "level": item.level,
                "language": item.language,
                "catalogue_version": catalogue.version,
            }
            # The first checks are spread over the whole interval, so the sites never get many requests at once.
            first_check = now + CHECK_INTERVAL * number / len(catalogue.sources)
            await self._session.execute(
                insert(SourceORM)
                .values(id=ids[item.url], url=item.url, next_check_at=first_check, **values)
                .on_conflict_do_update(index_elements=["id"], set_=values)
            )
            if item.reviewed_on is not None:
                await self._show_reviewed(ids[item.url], item.reviewed_on, now)
        await self._session.execute(
            insert(SourceTopicORM).values(
                [
                    {"source_id": ids[item.url], "topic_key": topic}
                    for item in catalogue.sources
                    for topic in sorted(item.topics)
                ]
            )
        )

    async def _show_reviewed(self, source_id: UUID, day: date, now: datetime) -> None:
        end_of_day = datetime.combine(day + timedelta(days=1), time(), UTC)
        await self._session.execute(
            update(SourceORM)
            .where(SourceORM.id == source_id, SourceORM.hidden_at < end_of_day)
            .values(hidden_at=None, failures=0, failing_since=None, next_check_at=now + CHECK_INTERVAL)
        )

    async def find(
        self, topic_keys: Collection[str], level: InterviewLevel, language: InterviewLanguage
    ) -> dict[str, list[Source]]:
        rows = await self._session.execute(
            select(SourceTopicORM.topic_key, SourceORM)
            .join(SourceORM, SourceORM.id == SourceTopicORM.source_id)
            .where(SourceTopicORM.topic_key.in_(list(topic_keys)), *_is_suitable(level, language))
        )
        found: dict[str, list[Source]] = defaultdict(list)
        for topic_key, row in rows.tuples():
            found[topic_key].append(_to_source(row))
        return dict(found)

    async def find_topic_keys(self, level: InterviewLevel, language: InterviewLanguage) -> set[str]:
        return set(
            await self._session.scalars(
                select(SourceTopicORM.topic_key)
                .join(SourceORM, SourceORM.id == SourceTopicORM.source_id)
                .where(*_is_suitable(level, language))
                .distinct()
            )
        )


class LinkRepository(ILinkRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def take_due(self, now: datetime) -> SourceLink | None:
        row = await self._session.scalar(
            select(SourceORM)
            .where(SourceORM.hidden_at.is_(None), SourceORM.next_check_at <= now)
            .order_by(SourceORM.next_check_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return _to_link(row) if row else None

    async def get(self, source_id: UUID) -> SourceLink | None:
        row = await self._session.scalar(select(SourceORM).where(SourceORM.id == source_id).with_for_update())
        return _to_link(row) if row else None

    async def save(self, link: SourceLink) -> None:
        row = await self._session.get_one(SourceORM, link.source_id)
        row.next_check_at, row.checked_at, row.available_at = link.next_check_at, link.checked_at, link.available_at
        row.failing_since, row.failures, row.hidden_at = link.failing_since, link.failures, link.hidden_at
        await self._session.flush()

    async def get_hosts(self) -> set[str]:
        return {get_public_host(url) for url in await self._session.scalars(select(SourceORM.url))}

    async def is_another_available_since(self, source_id: UUID, moment: datetime) -> bool:
        found = await self._session.scalar(
            select(SourceORM.id).where(SourceORM.id != source_id, SourceORM.available_at > moment).limit(1)
        )
        return found is not None


class PreferenceRepository(IPreferenceRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: UUID) -> SourceFormat | None:
        stored = await self._session.scalar(
            select(SourcePreferenceORM.preferred_format).where(SourcePreferenceORM.user_id == user_id)
        )
        return SourceFormat(stored) if stored else None

    async def save(self, user_id: UUID, preferred: SourceFormat | None) -> None:
        if preferred is None:
            await self._session.execute(delete(SourcePreferenceORM).where(SourcePreferenceORM.user_id == user_id))
            return
        await self._session.execute(
            insert(SourcePreferenceORM)
            .values(user_id=user_id, preferred_format=preferred)
            .on_conflict_do_update(index_elements=["user_id"], set_={"preferred_format": preferred})
        )


class MatchRepository(IMatchRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find(
        self, topic_keys: Collection[str], level: InterviewLevel, language: InterviewLanguage
    ) -> dict[str, TopicMatch]:
        rows = await self._session.scalars(
            select(SourceMatchORM).where(
                SourceMatchORM.topic_key.in_(list(topic_keys)),
                SourceMatchORM.level == level,
                SourceMatchORM.language == language,
            )
        )
        return {
            row.topic_key: TopicMatch(
                topic_key=row.topic_key,
                level=level,
                language=language,
                workspace_id=row.workspace_id,
                matched_key=row.matched_key,
                offer=row.offer,
            )
            for row in rows
        }

    async def save(self, matches: Sequence[TopicMatch], now: datetime) -> None:
        # One order of the rows in every transaction, so two instances never wait for each other.
        for item in sorted(matches, key=lambda match: match.topic_key):
            changes = {"matched_key": item.matched_key, "offer": item.offer, "matched_at": now}
            await self._session.execute(
                insert(SourceMatchORM)
                .values(
                    topic_key=item.topic_key,
                    level=item.level,
                    language=item.language,
                    workspace_id=item.workspace_id,
                    **changes,
                )
                .on_conflict_do_update(index_elements=["topic_key", "level", "language"], set_=changes)
            )

    async def add_request(self, request: MatchRequest) -> None:
        await self._session.execute(
            insert(SourceMatchRequestORM)
            .values(session_id=request.session_id, created_at=request.created_at, due_at=request.due_at)
            .on_conflict_do_nothing(index_elements=["session_id"])
        )

    async def take_due_request(self, now: datetime) -> MatchRequest | None:
        row = await self._session.scalar(
            select(SourceMatchRequestORM)
            .where(SourceMatchRequestORM.due_at <= now)
            .order_by(SourceMatchRequestORM.due_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return MatchRequest(session_id=row.session_id, created_at=row.created_at, due_at=row.due_at) if row else None

    async def plan_request(self, request: MatchRequest) -> None:
        await self._session.execute(
            update(SourceMatchRequestORM)
            .where(SourceMatchRequestORM.session_id == request.session_id)
            .values(due_at=request.due_at)
        )

    async def delete_request(self, session_id: UUID) -> bool:
        deleted = await self._session.scalar(
            delete(SourceMatchRequestORM)
            .where(SourceMatchRequestORM.session_id == session_id)
            .returning(SourceMatchRequestORM.session_id)
        )
        return deleted is not None


class DemandRepository(IDemandRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self, topics: Mapping[str, int], level: InterviewLevel, language: InterviewLanguage, day: date
    ) -> None:
        for topic_key, count in sorted(topics.items()):
            await self._session.execute(
                insert(SourceDemandORM)
                .values(topic_key=topic_key, level=level, language=language, reports=count, last_reported_on=day)
                .on_conflict_do_update(
                    index_elements=["topic_key", "level", "language"],
                    set_={"reports": SourceDemandORM.reports + count, "last_reported_on": day},
                )
            )


def _is_suitable(level: InterviewLevel, language: InterviewLanguage) -> tuple[ColumnElement[Any], ...]:
    return (
        SourceORM.hidden_at.is_(None),
        SourceORM.language == language,
        SourceORM.level.in_(get_suitable_levels(level)),
    )


def _to_source(row: SourceORM) -> Source:
    return Source(
        id=row.id,
        url=row.url,
        title=row.title,
        format=SourceFormat(row.format),
        level=InterviewLevel(row.level),
        language=InterviewLanguage(row.language),
    )


def _to_link(row: SourceORM) -> SourceLink:
    return SourceLink(
        source_id=row.id,
        url=row.url,
        next_check_at=row.next_check_at,
        checked_at=row.checked_at,
        available_at=row.available_at,
        failing_since=row.failing_since,
        failures=row.failures,
        hidden_at=row.hidden_at,
    )
