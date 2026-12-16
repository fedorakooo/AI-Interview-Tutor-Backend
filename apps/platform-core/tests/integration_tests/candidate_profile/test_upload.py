import asyncio
from typing import Any

import pytest

from platform_core.candidate_profile.policies import MAX_FILE_BYTES
from platform_core.candidate_profile.repository import CvRepository
from platform_core.config import Settings
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from tests.integration_tests.candidate_profile.conftest import CONSENT, PDF, Cvs, code
from tests.integration_tests.tcp_proxy import TcpProxy


async def test_upload_stores_the_file_the_record_and_the_task(cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    workspace_id = await cvs.personal(robin)

    cv = await cvs.add(workspace_id, robin)

    assert (cv["status"], cv["original_filename"], cv["error_code"]) == ("pending", "robin.pdf", None)
    key = f"cvs/{robin.user_id}/{cv['correlation_id']}.pdf"
    assert await cvs.bucket.keys() == {key}
    [task] = await cvs.tasks()
    assert (task["correlation_id"], task["user_id"], task["s3_object_key"]) == (
        cv["correlation_id"],
        str(robin.user_id),
        key,
    )
    # The name of the file often holds the name of the person.
    assert task["original_filename"] is None
    assert [(row.action, str(row.target_id), row.details) for row in await cvs.audit(workspace_id)] == [
        ("cv.uploaded", cv["id"], {})
    ]
    assert (await robin.request("GET", f"/workspaces/{workspace_id}/cvs")).json() == [cv]
    assert (await cvs.get(workspace_id, cv, robin))["data"] is None


@pytest.mark.parametrize(
    ("content", "content_type", "expected"),
    [
        (b"", "application/pdf", (400, "FILE_EMPTY")),
        (b"hello", "application/pdf", (400, "INVALID_PDF")),
        (PDF, "text/plain", (415, "UNSUPPORTED_MEDIA_TYPE")),
        (PDF.ljust(MAX_FILE_BYTES + 1), "application/pdf", (413, "FILE_TOO_LARGE")),
    ],
)
async def test_wrong_file_is_refused_with_a_code(
    cvs: Cvs, content: bytes, content_type: str, expected: tuple[int, str]
) -> None:
    robin = await cvs.consenting("robin")
    assert code(await cvs.upload(await cvs.personal(robin), robin, content, content_type)) == expected
    files = {"file": ("robin.pdf", content, content_type)}
    assert code(await robin.request("POST", "/user/me/cv/", files=files)) == expected
    assert await cvs.bucket.keys() == set()


async def test_file_of_exactly_ten_megabytes_is_accepted(cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    response = await cvs.upload(await cvs.personal(robin), robin, PDF.ljust(MAX_FILE_BYTES))
    assert response.status_code == 202


async def test_upload_needs_the_consent_to_the_current_version(cvs: Cvs) -> None:
    robin = await cvs.person("robin")
    workspace_id = await cvs.personal(robin)
    assert code(await cvs.upload(workspace_id, robin)) == (409, "CV_CONSENT_REQUIRED")

    await cvs.query(
        "INSERT INTO consents (user_id, kind, document_version) VALUES (:id, 'cv_ai_provider', '2020-01-01')",
        id=robin.user_id,
    )
    assert code(await cvs.upload(workspace_id, robin)) == (409, "CV_CONSENT_REQUIRED")
    assert await cvs.bucket.keys() == set()
    assert await cvs.tasks() == []

    assert (await robin.request("POST", "/user/me/consents", json=CONSENT)).status_code == 201
    await cvs.add(workspace_id, robin)


@pytest.mark.parametrize("attempt", range(3))
async def test_two_parallel_uploads_after_four_cvs_leave_five(
    cvs: Cvs, monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    robin = await cvs.consenting("robin")
    workspace_id = await cvs.personal(robin)
    for _ in range(4):
        await cvs.add(workspace_id, robin)
    count = CvRepository.count

    async def count_and_wait(self: CvRepository, *args: Any) -> int:
        found = await count(self, *args)
        await asyncio.sleep(0.2)
        return found

    monkeypatch.setattr(CvRepository, "count", count_and_wait)
    responses = await asyncio.gather(cvs.upload(workspace_id, robin), cvs.upload(workspace_id, robin))

    assert sorted(response.status_code for response in responses) == [202, 409]
    [refused] = [response for response in responses if response.status_code == 409]
    assert code(refused) == (409, "CV_LIMIT_REACHED")
    assert len((await robin.request("GET", f"/workspaces/{workspace_id}/cvs")).json()) == 5
    # The file of the refused upload was stored and deleted again.
    assert len(await cvs.bucket.keys()) == len(await cvs.tasks()) == 5


async def test_limit_is_counted_for_every_person_and_workspace(cvs: Cvs) -> None:
    owner, robin = await cvs.consenting("alice"), await cvs.consenting("robin")
    acme = await cvs.organization(owner)
    await cvs.enter(acme, owner, robin)
    for _ in range(5):
        await cvs.add(acme, robin)
    assert code(await cvs.upload(acme, robin)) == (409, "CV_LIMIT_REACHED")
    await cvs.add(acme, owner)
    await cvs.add(await cvs.personal(robin), robin)


async def test_failed_transaction_leaves_no_file(cvs: Cvs, monkeypatch: pytest.MonkeyPatch) -> None:
    robin = await cvs.consenting("robin")
    workspace_id = await cvs.personal(robin)
    stored: list[set[str]] = []

    async def fail(*_: Any, **__: Any) -> None:
        stored.append(await cvs.bucket.keys())
        raise RuntimeError("database")

    monkeypatch.setattr(SqlAlchemyOutbox, "add_task", fail)
    with pytest.raises(RuntimeError, match="database"):
        await cvs.upload(workspace_id, robin)

    assert len(stored[0]) == 1
    assert await cvs.bucket.keys() == set()
    assert await cvs.query("SELECT 1 FROM cv_documents") == []


async def test_upload_without_the_storage_changes_nothing(settings: Settings, cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    workspace_id = await cvs.personal(robin)
    url = settings.s3.endpoint_url
    host, port = url.removeprefix("http://").split(":")
    async with TcpProxy(host, int(port)) as proxy:
        settings.s3.endpoint_url = f"http://127.0.0.1:{proxy.port}"
        await proxy.stop()
        async with cvs.another_app() as client:
            robin.client = client
            assert code(await cvs.upload(workspace_id, robin)) == (503, "S3_UPLOAD_FAILED")
    assert await cvs.query("SELECT 1 FROM cv_documents") == []
    assert await cvs.tasks() == []


async def test_cv_is_visible_only_to_its_owner_in_its_workspace(cvs: Cvs) -> None:
    owner, admin, robin = [await cvs.consenting(name) for name in ("alice", "boris", "robin")]
    acme = await cvs.organization(owner)
    await cvs.enter(acme, owner, admin, "admin")
    await cvs.enter(acme, owner, robin)
    personal = await cvs.personal(robin)
    in_personal, in_acme = await cvs.add(personal, robin), await cvs.add(acme, robin)

    for workspace_id, own, foreign in ((personal, in_personal, in_acme), (acme, in_acme, in_personal)):
        assert (await robin.request("GET", f"/workspaces/{workspace_id}/cvs")).json() == [own]
        for method in ("GET", "DELETE"):
            response = await robin.request(method, f"/workspaces/{workspace_id}/cvs/{foreign['id']}")
            assert code(response) == (404, "CV_NOT_FOUND")
    for manager in (owner, admin):
        assert (await manager.request("GET", f"/workspaces/{acme}/cvs")).json() == []
        for method in ("GET", "DELETE"):
            response = await manager.request(method, f"/workspaces/{acme}/cvs/{in_acme['id']}")
            assert code(response) == (404, "CV_NOT_FOUND")
        assert code(await manager.request("GET", f"/workspaces/{personal}/cvs")) == (404, "WORKSPACE_NOT_FOUND")
        assert code(await cvs.upload(personal, manager)) == (404, "WORKSPACE_NOT_FOUND")


async def test_old_routes_work_with_the_personal_workspace_without_a_consent(cvs: Cvs) -> None:
    robin = await cvs.person("robin")
    assert code(await robin.request("GET", "/user/me/cv/status")) == (404, "CV_NOT_FOUND")

    accepted = []
    for name in ("first.pdf", "second.pdf"):
        response = await robin.request("POST", "/user/me/cv/", files={"file": (name, PDF, "application/pdf")})
        assert response.status_code == 202
        accepted.append(response.json())
    first, second = accepted
    assert first == {
        "correlation_id": first["correlation_id"],
        "status": "pending",
        "message": "CV upload accepted for analysis",
    }

    newest = (await robin.request("GET", "/user/me/cv/status")).json()
    assert (newest["correlation_id"], newest["original_filename"]) == (second["correlation_id"], "second.pdf")
    assert newest.keys() == {
        "correlation_id",
        "status",
        "original_filename",
        "error_code",
        "error_message",
        "created_at",
        "updated_at",
    }
    url = f"/user/me/cv/status?correlation_id={first['correlation_id']}"
    assert (await robin.request("GET", url)).json()["original_filename"] == "first.pdf"
    other = await cvs.person("boris")
    assert code(await other.request("GET", url)) == (404, "CV_NOT_FOUND")
    listed = (await robin.request("GET", f"/workspaces/{await cvs.personal(robin)}/cvs")).json()
    assert [cv["correlation_id"] for cv in listed] == [second["correlation_id"], first["correlation_id"]]
