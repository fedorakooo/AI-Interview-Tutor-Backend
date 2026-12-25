"""Uploads a CV and kills the process right after the commit, before anything is published. A test runs this file."""

import asyncio
import os
import sys
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.orm import Session

from platform_core.candidate_profile.documents.use_cases import AnalysisRequests, UploadCv
from platform_core.candidate_profile.entities import CvFile
from platform_core.candidate_profile.storage import S3CvStorage
from platform_core.candidate_profile.unit_of_work import CandidateProfileUnitOfWork
from platform_core.config import Settings
from platform_core.platform.db.engine import create_engine, create_session_factory

CRASH_EXIT_CODE = 9


class LastStepStorage(S3CvStorage):
    """The only transaction after the file is stored is the one that creates the record and the task."""

    async def put(self, key: str, content: bytes, content_type: str = "application/pdf") -> None:
        await super().put(key, content, content_type)
        event.listen(Session, "after_commit", lambda session: os._exit(CRASH_EXIT_CODE))


async def main(workspace_id: UUID, user_id: UUID) -> None:
    settings = Settings()
    session_factory = create_session_factory(create_engine(settings.postgres))
    upload_cv = UploadCv(
        lambda: CandidateProfileUnitOfWork(session_factory),
        LastStepStorage(settings.s3),
        AnalysisRequests(settings.rabbitmq.cv_analyzer_queue_name),
    )
    await upload_cv(workspace_id, user_id, CvFile(b"%PDF-1.7 test", "application/pdf"))


if __name__ == "__main__":
    asyncio.run(main(UUID(sys.argv[1]), UUID(sys.argv[2])))
