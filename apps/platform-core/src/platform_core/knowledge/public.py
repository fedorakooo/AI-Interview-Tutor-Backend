"""What the other modules may use from Knowledge."""

from datetime import datetime
from typing import Any
from uuid import UUID

from platform_core.knowledge.adaptive_interviews import read_reasons
from platform_core.knowledge.dictionary import read_skill_dictionary
from platform_core.knowledge.entities import build_profile
from platform_core.knowledge.repository import ProfileRepository
from platform_core.knowledge.schemas import KnowledgeProfileResponse
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.training.public import find_topic_reasons

__all__ = ["export_profile"]


async def export_profile(workspace_id: UUID, user_id: UUID, uow: SqlAlchemyUnitOfWork, now: datetime) -> dict[str, Any]:
    """Return the profile of one person and why the topics of the adaptive interviews were chosen, ready for JSON.

    Check no access.
    """
    evidence = await ProfileRepository(uow.session).find_evidence(workspace_id, user_id)
    skills = build_profile(evidence, read_skill_dictionary(), now)
    reasons = await find_topic_reasons(workspace_id, user_id, uow)
    return {
        **KnowledgeProfileResponse.from_skills(skills).model_dump(mode="json"),
        "adaptive_interviews": [
            {"session_id": str(session_id), "topics": [item.model_dump(mode="json") for item in read_reasons(found)]}
            for session_id, found in reasons.items()
        ],
    }
