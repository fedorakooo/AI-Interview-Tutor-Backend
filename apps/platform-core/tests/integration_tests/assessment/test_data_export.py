"""The copy of the personal data. The storage is in memory, and Interview Runtime is the fake of the reports."""

import json
import zipfile
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from typing import Any

import httpx
import pytest

from platform_core.assessment.adapters.interview_results import RuntimeInterviewResults
from platform_core.candidate_profile.deletion.files import DeleteCvFiles
from platform_core.candidate_profile.public import CvStorageError, ICvStorage
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.data_export.contents import PersonalData
from platform_core.data_export.entities import EXPORT_LIFETIME, LINK_LIFETIME, MAX_ATTEMPTS
from platform_core.data_export.repository import DataExportUnitOfWork
from platform_core.data_export.use_cases import BuildExports, DeleteExpiredExports
from tests.integration_tests.assessment.conftest import Reports
from tests.integration_tests.assessment.test_history import answer
from tests.integration_tests.identity.conftest import Session

EXPORT = "/user/me/data-export"


@dataclass
class MemoryStorage(ICvStorage):
    files: dict[str, bytes] = field(default_factory=dict)
    is_down: bool = False

    async def put(self, key: str, content: bytes, content_type: str = "application/pdf") -> None:
        self._check()
        self.files[key] = content

    async def get(self, key: str) -> bytes | None:
        self._check()
        return self.files.get(key)

    async def delete(self, key: str) -> None:
        self._check()
        self.files.pop(key, None)

    async def find_old(self, prefix: str, stored_before: datetime) -> AsyncIterator[list[str]]:
        self._check()
        yield []

    def _check(self) -> None:
        if self.is_down:
            raise CvStorageError("EndpointConnectionError")


@dataclass
class Exports:
    reports: Reports
    storage: MemoryStorage

    def __post_init__(self) -> None:
        interviews = RuntimeInterviewResults(self.reports.runtime.client(base_url="http://runtime"))
        data = PersonalData(self.unit_of_work, interviews, self.storage, self.reports.clock)
        self.build = BuildExports(self.unit_of_work, data, self.storage, self.reports.clock)
        self.delete_expired = DeleteExpiredExports(self.unit_of_work, self.reports.clock)

    def unit_of_work(self) -> DataExportUnitOfWork:
        return DataExportUnitOfWork(self.reports.session_factory)

    async def request(self, person: Session) -> None:
        """The application has the real clock, which is a little ahead of the clock of the test."""
        response = await person.request("POST", EXPORT)
        assert (response.status_code, response.json()["status"]) == (202, "pending"), response.text
        self.reports.wait(minutes=1)

    async def status(self, person: Session) -> str:
        response = await person.request("GET", EXPORT)
        assert response.status_code == 200, response.text
        return str(response.json()["status"])

    async def link(self, person: Session) -> str:
        response = await person.request("POST", f"{EXPORT}/link")
        assert response.status_code == 201, response.text
        assert response.headers["Cache-Control"] == "no-store"
        return str(response.json()["path"])

    async def download(self, path: str) -> httpx.Response:
        """Without a sign-in, as the browser follows the link."""
        return await self.reports.identity.client.get(path)

    async def open(self, person: Session) -> tuple[dict[str, Any], dict[str, bytes]]:
        """Return the data and the files of the archive."""
        response = await self.download(await self.link(person))
        assert (response.status_code, response.headers["Content-Type"]) == (200, "application/zip")
        assert response.headers["Cache-Control"] == "no-store"
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        return json.loads(files.pop("data.json")), files

    async def delete_files(self) -> None:
        def unit_of_work() -> CandidateProfileUnitOfWork:
            return CandidateProfileUnitOfWork(self.reports.session_factory)

        await DeleteCvFiles(unit_of_work, self.storage)()


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> MemoryStorage:
    """The application gets it instead of S3."""
    storage = MemoryStorage()
    monkeypatch.setattr("platform_core.candidate_profile.module.S3CvStorage", lambda _: storage)
    return storage


@pytest.fixture
def exports(storage: MemoryStorage, reports: Reports) -> Exports:
    return Exports(reports, storage)


async def add_cv(exports: Exports, workspace_id: str, owner: Session, content: bytes) -> str:
    cv_id = await exports.reports.add_cv(workspace_id, owner)
    exports.storage.files[f"cvs/{owner.user_id}/{cv_id}.pdf"] = content
    return cv_id


async def test_copy_has_everything_personal_and_nothing_of_the_organization(exports: Exports) -> None:
    reports = exports.reports
    owner = await reports.person("alice")
    acme = await reports.organization(owner)
    await reports.allow_self_training(acme, owner)
    robin = await reports.join(acme, owner, "robin")
    await reports.accept(robin)
    personal = await reports.personal(robin)
    cv_id = await add_cv(exports, personal, robin, b"%PDF personal")
    await add_cv(exports, acme, robin, b"%PDF corporate")
    own = await reports.finished_report(robin, personal)
    assert (await reports.complain(personal, robin, own, comment="Private complaint")).status_code == 200
    await reports.deliver_end(own)
    corporate = await reports.finished_report(robin, acme)
    await reports.deliver_end(corporate)
    others = await reports.finished_report(owner)
    await reports.deliver_end(others)
    await reports.order_quiz(robin, personal, "Private quiz")
    await reports.order_quiz(robin, acme, "Corporate quiz")
    preference = await robin.request("PUT", "/users/me/source-preferences", json={"preferred_format": "book"})
    assert preference.status_code == 200, preference.text

    await exports.request(robin)
    assert await exports.build()
    assert await exports.status(robin) == "ready"
    data, files = await exports.open(robin)

    assert (data["profile"]["id"], data["profile"]["email"]) == (str(robin.user_id), "robin@example.com")
    assert [item["kind"] for item in data["consents"]] == ["cv_ai_provider"]
    assert data["preferred_source_format"] == "book"
    assert data["notification_preferences"]["email_marketing"] is False
    [cv] = data["cvs"]
    assert (cv["id"], cv["file"], cv["data"]["user_name"]) == (cv_id, f"cvs/{cv_id}.pdf", "Robin Vale")
    assert files == {f"cvs/{cv_id}.pdf": b"%PDF personal"}
    [interview] = data["interviews"]
    assert (interview["id"], interview["status"]) == (own, "completed")
    assert (interview["report"]["summary"], interview["report"]["overall_score"]) == ("A clear summary.", 100)
    skills = data["knowledge_profile"]["skills"]
    assert {item["level"] for item in skills} == {"strong"}
    assert {result["session_id"] for item in skills for result in item["evidence"]} == {own}
    assert interview["complaint"]["comment"] == "Private complaint"
    assert interview["transcript"] == [item.model_dump() for item in reports.runtime.results[own].messages]
    assert [(item["topic"], item["status"]) for item in data["quizzes"]] == [("Private quiz", "generating")]
    text = json.dumps(data)
    for foreign in (acme, "Acme", "Corporate quiz", corporate, others, "hashed_password", "mfa"):
        assert foreign not in text


async def test_outages_only_delay_the_copy(exports: Exports) -> None:
    reports = exports.reports
    robin = await reports.person("robin")
    await reports.deliver_end(await reports.finished_report(robin))
    await exports.request(robin)

    reports.runtime.is_down = True
    assert await exports.build()
    assert not await exports.build()
    reports.runtime.is_down, exports.storage.is_down = False, True
    reports.wait(minutes=5)
    assert await exports.build()
    assert await exports.status(robin) == "pending"
    assert answer(await robin.request("POST", f"{EXPORT}/link")) == (409, "DATA_EXPORT_NOT_READY")
    exports.storage.is_down = False
    reports.wait(minutes=5)
    assert await exports.build()
    assert await exports.status(robin) == "ready"


async def test_copy_fails_after_the_last_attempt_and_can_be_requested_again(exports: Exports) -> None:
    robin = await exports.reports.person("robin")
    await exports.request(robin)
    exports.storage.is_down = True
    for _ in range(MAX_ATTEMPTS + 1):
        assert await exports.build()
        exports.reports.wait(minutes=5)
    assert await exports.status(robin) == "failed"
    assert not await exports.build()

    exports.storage.is_down = False
    await exports.request(robin)
    assert await exports.status(robin) == "pending"


async def test_erased_transcript_and_lost_file_do_not_stop_the_copy(exports: Exports) -> None:
    reports = exports.reports
    robin = await reports.person("robin")
    await reports.accept(robin)
    await reports.add_cv(await reports.personal(robin), robin)
    session_id = await reports.finished_report(robin)
    await reports.deliver_end(session_id)
    reports.runtime.results.clear()

    await exports.request(robin)
    await exports.build()
    data, files = await exports.open(robin)

    assert (data["interviews"][0]["transcript"], data["cvs"][0]["file"], files) == (None, None, {})


async def test_link_is_short_and_the_last_one_wins(exports: Exports) -> None:
    robin = await exports.reports.person("robin")
    assert answer(await robin.request("GET", EXPORT)) == (404, "DATA_EXPORT_NOT_FOUND")
    assert answer(await robin.request("POST", f"{EXPORT}/link")) == (404, "DATA_EXPORT_NOT_FOUND")
    await exports.request(robin)
    await exports.build()

    first, second = await exports.link(robin), await exports.link(robin)
    assert (await exports.download(first)).status_code == 404
    assert (await exports.download(second)).status_code == 200
    assert (await exports.download(f"{second}x")).status_code == 404
    # The database keeps only the hash of the token.
    token = second.rsplit("/", 1)[1]
    [row] = await exports.reports.query("SELECT token_hash FROM data_exports")
    assert row.token_hash != token
    exports.storage.is_down = True
    assert answer(await exports.download(second)) == (503, "DATA_EXPORT_UNAVAILABLE")
    exports.storage.is_down = False
    await exports.reports.query(
        "UPDATE data_exports SET link_expires_at = link_expires_at - CAST(:life AS interval)", life=LINK_LIFETIME
    )
    assert answer(await exports.download(second)) == (404, "DATA_EXPORT_NOT_FOUND")


async def test_copy_expires_and_a_new_one_replaces_it(exports: Exports) -> None:
    robin = await exports.reports.person("robin")
    await exports.request(robin)
    assert (await robin.request("POST", EXPORT)).status_code == 202
    assert len(await exports.reports.query("SELECT 1 FROM data_exports")) == 1
    await exports.build()
    [first] = exports.storage.files

    await exports.request(robin)
    await exports.build()
    await exports.delete_files()
    [second] = exports.storage.files
    assert second != first

    assert not await exports.delete_expired()
    exports.reports.now += EXPORT_LIFETIME
    assert await exports.delete_expired()
    await exports.delete_files()
    assert exports.storage.files == {}
    assert (await robin.request("GET", EXPORT)).status_code == 404


async def test_copy_disappears_with_the_account(exports: Exports) -> None:
    robin = await exports.reports.person("robin")
    await exports.request(robin)
    await exports.build()
    assert len(exports.storage.files) == 1

    await exports.reports.delete_account(robin)
    assert await exports.reports.deletion_status(robin) == "erasing"
    await exports.delete_files()

    assert exports.storage.files == {}
    assert await exports.reports.query("SELECT 1 FROM data_exports") == []
    assert await exports.reports.deletion_status(robin) == "completed"


async def test_copy_that_ends_after_the_account_is_deleted_too(exports: Exports) -> None:
    robin = await exports.reports.person("robin")
    await exports.request(robin)
    put = exports.storage.put

    async def put_late(key: str, content: bytes, content_type: str = "application/pdf") -> None:
        await exports.reports.delete_account(robin)
        await exports.delete_files()
        await put(key, content, content_type)

    exports.storage.put = put_late  # type: ignore[method-assign]
    assert await exports.build()
    assert len(exports.storage.files) == 1
    await exports.delete_files()
    assert exports.storage.files == {}
