from ai_providers import AiAgent, AiModels

from src.agents.spec_drafter.mapper import SpecDraftMapper
from src.agents.spec_drafter.prompts import SPEC_INSTRUCTIONS, render_request
from src.agents.spec_drafter.schemas import SpecDraftSchema
from src.domain.interfaces.ai.spec_drafter import ISpecDrafter
from src.domain.value_objects.draft_brief import DraftBrief
from src.domain.value_objects.spec_draft import SpecDraft


class SpecDrafter(ISpecDrafter):
    def __init__(self, models: AiModels) -> None:
        self._agent: AiAgent[None, SpecDraftSchema] = AiAgent(
            models, name="spec_drafter", instructions=SPEC_INSTRUCTIONS, output_type=SpecDraftSchema, temperature=0.3
        )

    async def draft(self, request: DraftBrief) -> SpecDraft:
        result = await self._agent.run(render_request(request))
        return SpecDraftMapper.to_domain(result.output)
