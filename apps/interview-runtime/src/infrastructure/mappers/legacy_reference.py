from uuid import UUID

from pydantic import BaseModel, ConfigDict


# TEMP(step-5.12): the identifiers of the old path that the engine carries without reading them.
class LegacyReference(BaseModel):
    model_config = ConfigDict(frozen=True)

    organization_id: UUID
    vacancy_id: UUID
    invitation_id: UUID
