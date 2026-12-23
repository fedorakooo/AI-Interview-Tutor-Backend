"""The data of a CV disappears at once, and its file disappears even when the storage is down at that moment."""

import httpx
import pytest

from platform_core.candidate_profile.deletion import files
from platform_core.candidate_profile.deletion.files import DeleteCvFiles, DeleteOrphanCvFiles
from platform_core.candidate_profile.deletion.steps import DeleteCvsOfAccount
from platform_core.candidate_profile.storage import S3CvStorage
from platform_core.config import Settings
from platform_core.identity.profile.deletion import FinishAccountDeletions
from platform_core.identity.unit_of_work import IdentityUnitOfWork
from platform_core.platform.clock import utc_now
from platform_core.platform.db.engine import create_session_factory
from tests.integration_tests.candidate_profile.conftest import Cvs, completed
from tests.integration_tests.tcp_proxy import TcpProxy

WAITING = "SELECT object_key, attempts FROM cv_file_deletions ORDER BY object_key"


async def delete_files(cvs: Cvs) -> None:
    await DeleteCvFiles(cvs.unit_of_work, S3CvStorage(cvs.settings.s3))()


async def test_deleted_cv_leaves_neither_data_nor_a_file(cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    workspace_id = await cvs.personal(robin)
    kept, deleted = await cvs.add(workspace_id, robin), await cvs.add(workspace_id, robin)
    await cvs.start()
    await cvs.publish(completed(deleted["correlation_id"]))
    await cvs.wait_for_marker()
    await cvs.running.aclose()
    before = await cvs.bucket.keys()

    url = f"/workspaces/{workspace_id}/cvs/{deleted['id']}"
    assert (await robin.request("DELETE", url)).status_code == 204
    assert (await robin.request("DELETE", url)).status_code == 404
    rows = await cvs.query("SELECT id::text FROM cv_documents WHERE user_id = :id", id=robin.user_id)
    assert [row.id for row in rows] == [kept["id"]]
    assert (await cvs.internal("GET", deleted["correlation_id"])).status_code == 404

    await delete_files(cvs)
    assert before - await cvs.bucket.keys() == {f"cvs/{robin.user_id}/{deleted['correlation_id']}.pdf"}
    assert await cvs.query(WAITING) == []
    assert [row.action for row in await cvs.audit(workspace_id)] == ["cv.uploaded", "cv.uploaded", "cv.deleted"]


async def test_deletion_continues_after_a_failure_of_the_storage(settings: Settings, cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    workspace_id = await cvs.personal(robin)
    cv = await cvs.add(workspace_id, robin)
    [key] = await cvs.bucket.keys()
    url = httpx.URL(settings.s3.endpoint_url)
    async with TcpProxy(url.host, url.port or 80) as proxy:
        settings.s3.endpoint_url = f"http://127.0.0.1:{proxy.port}"
        await proxy.stop()
        assert (await robin.request("DELETE", f"/workspaces/{workspace_id}/cvs/{cv['id']}")).status_code == 204
        await delete_files(cvs)
        assert await cvs.query("SELECT 1 FROM cv_documents") == []
        assert await cvs.query(WAITING) == [(key, 1)]
        assert await cvs.bucket.keys() == {key}

        await proxy.start()
        await delete_files(cvs)
        # The next attempt waits, so a broken storage is not asked all the time.
        assert await cvs.query(WAITING) == [(key, 1)]
        await cvs.query("UPDATE cv_file_deletions SET next_attempt_at = now()")
        await delete_files(cvs)
    assert await cvs.query(WAITING) == []
    assert await cvs.bucket.keys() == set()


async def test_deleted_account_takes_its_cvs_from_every_workspace(cvs: Cvs) -> None:
    owner, robin = await cvs.consenting("alice"), await cvs.consenting("robin")
    acme = await cvs.organization(owner)
    await cvs.enter(acme, owner, robin)
    kept = await cvs.add(acme, owner)
    await cvs.add(acme, robin)
    await cvs.add(await cvs.personal(robin), robin)

    assert (await robin.request("DELETE", "/user/me/")).status_code == 204

    rows = await cvs.query("SELECT correlation_id::text FROM cv_documents")
    assert [row.correlation_id for row in rows] == [kept["correlation_id"]]
    assert await cvs.query("SELECT 1 FROM consents WHERE user_id = :id", id=robin.user_id) == []
    await delete_files(cvs)
    assert await cvs.bucket.keys() == {f"cvs/{owner.user_id}/{kept['correlation_id']}.pdf"}


async def test_account_deletion_waits_for_the_storage(settings: Settings, cvs: Cvs) -> None:
    robin = await cvs.consenting("robin")
    await cvs.add(await cvs.personal(robin), robin)
    finish = FinishAccountDeletions(
        lambda: IdentityUnitOfWork(create_session_factory(cvs.identity.engine)), [DeleteCvsOfAccount()], utc_now
    )
    status = "SELECT status FROM account_deletions"
    url = httpx.URL(settings.s3.endpoint_url)
    async with TcpProxy(url.host, url.port or 80) as proxy:
        settings.s3.endpoint_url = f"http://127.0.0.1:{proxy.port}"
        await proxy.stop()
        assert (await robin.request("DELETE", "/user/me/")).status_code == 204
        await delete_files(cvs)
        await finish()
        assert await cvs.query(status) == [("erasing",)]
        assert len(await cvs.bucket.keys()) == 1

        await proxy.start()
        await cvs.query("UPDATE cv_file_deletions SET next_attempt_at = now()")
        await delete_files(cvs)
        await finish()
    assert await cvs.query(status) == [("completed",)]
    assert await cvs.bucket.keys() == set()


async def test_refused_account_deletion_keeps_the_cvs(cvs: Cvs) -> None:
    owner = await cvs.consenting("alice")
    acme = await cvs.organization(owner)
    await cvs.add(acme, owner)
    assert (await owner.request("DELETE", "/user/me/")).status_code == 409
    assert len(await cvs.query("SELECT 1 FROM cv_documents")) == 1
    assert await cvs.query(WAITING) == []


async def test_former_member_loses_only_the_cvs_of_the_organization(cvs: Cvs) -> None:
    owner, robin = await cvs.consenting("alice"), await cvs.consenting("robin")
    acme = await cvs.organization(owner)
    await cvs.enter(acme, owner, robin)
    await cvs.add(acme, robin)
    others = await cvs.add(acme, owner)
    own = await cvs.add(await cvs.personal(robin), robin)

    response = await owner.request("DELETE", f"/workspaces/{acme}/members/{robin.user_id}")
    assert response.status_code == 204
    rows = await cvs.query("SELECT id::text FROM cv_documents")
    assert {row.id for row in rows} == {others["id"], own["id"]}
    await delete_files(cvs)
    assert len(await cvs.bucket.keys()) == 2


async def test_storage_returns_a_file_and_tells_that_it_is_missing(cvs: Cvs) -> None:
    storage = S3CvStorage(cvs.settings.s3)
    await storage.put("cvs/robin/exports/copy.zip", b"archive", "application/zip")
    assert await storage.get("cvs/robin/exports/copy.zip") == b"archive"
    assert await storage.get("cvs/robin/exports/missing.zip") is None


async def test_files_without_a_record_are_deleted_after_a_day(cvs: Cvs, monkeypatch: pytest.MonkeyPatch) -> None:
    robin = await cvs.person("robin")
    correlation_id = await cvs.add_old(robin)
    own, orphan = f"cvs/{robin.user_id}/{correlation_id}.pdf", f"cvs/{robin.user_id}/orphan.pdf"
    hiring = "assessment-cvs/attempt/cv.pdf"
    await cvs.bucket.put(orphan)
    await cvs.bucket.put(hiring)
    clean = DeleteOrphanCvFiles(cvs.unit_of_work, S3CvStorage(cvs.settings.s3))

    await clean()
    assert await cvs.bucket.keys() == {own, orphan, hiring}

    # A day passes: the storage sets the time of a file itself, so the limit moves instead.
    monkeypatch.setattr(files, "ORPHAN_AGE", -files.ORPHAN_AGE)
    await clean()
    # The files of the hiring flow have no record in Core and belong to user-management-service.
    assert await cvs.bucket.keys() == {own, hiring}
