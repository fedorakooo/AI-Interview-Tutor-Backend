from ai_providers import AiAgent, AiModels

from src.agents.hint_writer.prompts import HINT_INSTRUCTIONS, render_hint_request
from src.domain.interfaces.ai.hint_writer import IHintWriter
from src.domain.value_objects.hint_request import HintRequest


class HintWriter(IHintWriter):
    def __init__(self, models: AiModels) -> None:
        self._agent: AiAgent[None, str] = AiAgent(
            models, name="hint_writer", instructions=HINT_INSTRUCTIONS, output_type=str, temperature=0.4
        )

    async def write(self, request: HintRequest) -> str:
        result = await self._agent.run(render_hint_request(request), operation_id=request.operation_id)
        return result.output.strip()
