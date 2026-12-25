"""Runs Core with ``sample_extension`` in its own processes: the package is found only through the configuration."""

import asyncio
import os
import socket
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from platform_core.config import Settings
from platform_core.platform.messaging.broker import BrokerConnection
from tests.integration_tests.conftest import empty_database
from tests.integration_tests.test_migrations import query, schema

ROOT = Path(__file__).resolve().parents[2]
TABLES = "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
VERSIONS = "SELECT version_num FROM alembic_version ORDER BY version_num"


def environment(*extensions: str) -> dict[str, str]:
    names = ", ".join(f'"{name}"' for name in extensions)
    path = os.pathsep.join([str(ROOT / "src"), str(ROOT / "tests" / "extensions")])
    return {**os.environ, "PYTHONPATH": path, "EXTENSIONS": f"[{names}]"}


def run(module: str, *arguments: str, extensions: tuple[str, ...] = ("sample_extension",)) -> str:
    result = subprocess.run(
        [sys.executable, "-m", module, *arguments],
        cwd=ROOT,
        env=environment(*extensions),
        capture_output=True,
        text=True,
    )
    return f"exit {result.returncode}\n{result.stdout}{result.stderr}"


def migrate(*arguments: str, extensions: tuple[str, ...] = ("sample_extension",)) -> None:
    output = run("platform_core.migrate", *arguments, extensions=extensions)
    assert output.startswith("exit 0\n"), output


@pytest.fixture
def clean_database(migrated_database: None, alembic_config: Config) -> Iterator[None]:
    empty_database()
    yield
    empty_database()
    command.upgrade(alembic_config, "head")


def test_migrations_without_the_extension_are_those_of_core(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    tables, versions = query(TABLES), query(VERSIONS)
    empty_database()
    migrate("upgrade", "heads", extensions=())
    assert (query(TABLES), query(VERSIONS)) == (tables, versions)
    assert ("sample_notes",) not in tables


def test_migrations_with_the_extension_on_an_empty_database(clean_database: None) -> None:
    migrate("upgrade", "heads")
    assert {("sample_notes",), ("outbox_messages",)} <= set(query(TABLES))
    before = schema()
    migrate("upgrade", "heads")
    assert schema() == before
    # No difference between the models and the tables of Core and of the extension.
    migrate("check")


def test_extension_can_be_added_and_removed_later(clean_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    tables, versions = query(TABLES), query(VERSIONS)
    migrate("upgrade", "heads")
    assert query(TABLES) == sorted([*tables, ("sample_notes",)])

    migrate("downgrade", "sample_extension@base")
    assert (query(TABLES), query(VERSIONS)) == (tables, versions)
    migrate("upgrade", "heads", extensions=())
    assert query(TABLES) == tables


def test_core_gets_a_new_revision_after_the_extension(clean_database: None, alembic_config: Config) -> None:
    """The extension depends on an older revision of Core, so both histories grow on their own."""
    migrate("upgrade", "sample_extension@head")
    assert query(VERSIONS) == [("5a0000000002",)]
    assert ("outbox_messages",) not in query(TABLES)
    migrate("upgrade", "heads")
    core_head = ScriptDirectory.from_config(alembic_config).get_current_head()
    assert query(VERSIONS) == [("5a0000000002",), (core_head,)]
    assert ("outbox_messages",) in query(TABLES)


def test_core_does_not_migrate_a_database_with_unknown_tables(clean_database: None) -> None:
    migrate("upgrade", "heads")
    output = run("platform_core.migrate", "upgrade", "heads", extensions=())
    assert not output.startswith("exit 0")
    assert "Can't locate revision" in output


def test_wrong_migration_command_fails_instead_of_skipping_tables(clean_database: None) -> None:
    output = run("alembic", "upgrade", "head")
    assert not output.startswith("exit 0")
    assert "Run python -m platform_core.migrate" in output


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def is_ready(client: httpx.AsyncClient) -> bool:
    try:
        return (await client.get("/health/ready")).status_code == 200
    except httpx.TransportError:
        return False


@asynccontextmanager
async def running_core(*extensions: str) -> AsyncIterator[httpx.AsyncClient]:
    port = free_port()
    process = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "uvicorn", "platform_core.main:create_app", "--factory", "--port", str(port)),
        cwd=ROOT,
        env=environment(*extensions),
    )
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            async with asyncio.timeout(60):
                while not await is_ready(client):
                    assert process.returncode is None
                    await asyncio.sleep(0.1)
            async with asyncio.timeout(30):
                yield client
    finally:
        process.terminate()
        await process.wait()


async def delete_queues(settings: Settings, queue: str) -> None:
    broker = BrokerConnection(settings.rabbitmq)
    try:
        channel = await (await broker.get()).channel()
        for name in (queue, f"{queue}.dlq", *(f"{queue}.retry.{delay}ms" for delay in (10000, 60000, 300000))):
            await channel.queue_delete(name)
    finally:
        await broker.close()


@pytest.fixture
def database_with_extension(clean_database: None, settings: Settings) -> Iterator[None]:
    migrate("upgrade", "heads")
    yield
    asyncio.run(delete_queues(settings, "sample_extension.notes"))


async def test_extension_adds_a_route_and_an_event_handler(database_with_extension: None) -> None:
    async with running_core("sample_extension") as client:
        response = await client.post("/sample/notes", params={"text": "hello"})
        assert response.status_code == 202
        note = f"/sample/notes/{response.json()}"
        missing = await client.get("/sample/notes/00000000-0000-4000-8000-000000000000")
        assert (missing.status_code, missing.json()["code"]) == (404, "NOTE_NOT_FOUND")
        # The note appears only after the outbox, the broker and the handler have done their work.
        while (response := await client.get(note)).status_code == 404:
            await asyncio.sleep(0.1)
        assert response.json() == "hello"


async def test_core_runs_without_the_extension(migrated_database: None) -> None:
    async with running_core() as client:
        response = await client.get("/sample/notes/00000000-0000-4000-8000-000000000000")
        assert (response.status_code, response.json()["code"]) == (404, "NOT_FOUND")
