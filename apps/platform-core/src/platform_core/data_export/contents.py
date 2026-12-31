import asyncio
import json
import zipfile
from collections.abc import Callable, Iterable, Mapping
from io import BytesIO
from typing import Any, Final
from uuid import UUID

from platform_core.assessment.public import IInterviewResults, SessionResultNotFoundError, export_interviews
from platform_core.candidate_profile.public import CvDocument, ICvStorage, find_cvs
from platform_core.identity.public import export_account
from platform_core.knowledge.public import export_profile
from platform_core.learning.public import get_preferred_format
from platform_core.notifications.public import get_preferences
from platform_core.platform.clock import Clock
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.quizzes.public import export_quizzes
from platform_core.workspaces.public import get_personal_workspace

# What a person gets as the copy of their data: only the personal workspace, because the rest is of organizations.
FORMAT_VERSION: Final = 1
DATA_FILE: Final = "data.json"


class PersonalData:
    def __init__(
        self,
        unit_of_work: Callable[[], SqlAlchemyUnitOfWork],
        interviews: IInterviewResults,
        storage: ICvStorage,
        clock: Clock,
    ) -> None:
        """``unit_of_work`` must see the rows of the personal workspace without a request of its owner."""
        self._unit_of_work = unit_of_work
        self._interviews = interviews
        self._storage = storage
        self._clock = clock

    async def pack(self, user_id: UUID) -> bytes:
        """Return a ZIP archive. Raises RuntimeUnavailableError or CvStorageError, and then a later call can help."""
        async with self._unit_of_work() as uow:
            workspace = await get_personal_workspace(user_id, uow)
            account = await export_account(user_id, uow)
            preferred_format = await get_preferred_format(user_id, uow)
            notifications = (await get_preferences([user_id], uow.session))[user_id]
            cvs = await find_cvs(workspace.id, user_id, uow)
            interviews = await export_interviews(workspace.id, user_id, uow)
            knowledge_profile = await export_profile(workspace.id, user_id, uow, self._clock())
            quizzes = await export_quizzes(workspace.id, user_id, uow)

        documents, files = await self._read_cvs(cvs)
        data = {
            "format_version": FORMAT_VERSION,
            "created_at": self._clock().isoformat(),
            **account,
            "notification_preferences": notifications.model_dump(mode="json"),
            "preferred_source_format": preferred_format,
            "knowledge_profile": knowledge_profile,
            "cvs": documents,
            "interviews": [
                {
                    **item.data,
                    "transcript": await self._get_transcript(item.session_id) if item.has_transcript else None,
                }
                for item in interviews
            ],
            "quizzes": quizzes,
        }
        return await asyncio.to_thread(_zip, data, files)

    async def _read_cvs(self, cvs: Iterable[CvDocument]) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
        """Return the descriptions of the CVs and the stored files by their names in the archive."""
        documents: list[dict[str, Any]] = []
        files: dict[str, bytes] = {}
        for cv in cvs:
            name, content = f"cvs/{cv.id}.pdf", await self._storage.get(cv.object_key)
            if content is not None:
                files[name] = content
            documents.append(
                {
                    "id": str(cv.id),
                    "file": name if content is not None else None,
                    "original_filename": cv.original_filename,
                    "status": cv.status.value,
                    "uploaded_at": cv.created_at.isoformat(),
                    "data": cv.data,
                }
            )
        return documents, files

    async def _get_transcript(self, session_id: UUID) -> list[dict[str, Any]] | None:
        try:
            result = await self._interviews.get(session_id)
        except SessionResultNotFoundError:
            return None
        return [
            {"seq": seq, "role": message.role, "text": message.text, "is_skipped": message.is_skipped}
            for seq, message in sorted(result.messages.items())
        ]


def _zip(data: Mapping[str, Any], files: Mapping[str, bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(DATA_FILE, json.dumps(data, ensure_ascii=False, indent=2))
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()
