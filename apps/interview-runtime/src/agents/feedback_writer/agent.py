from ai_providers import AiAgent, AiModels

from src.agents.feedback_writer.prompts import FEEDBACK_INSTRUCTIONS, render_digest
from src.domain.interfaces.ai.feedback_writer import IFeedbackWriter
from src.domain.value_objects.feedback_digest import FeedbackDigest


class FeedbackWriter(IFeedbackWriter):
    def __init__(self, models: AiModels) -> None:
        self._agent: AiAgent[None, str] = AiAgent(
            models, name="feedback_writer", instructions=FEEDBACK_INSTRUCTIONS, output_type=str, temperature=0.5
        )

    async def write(self, digest: FeedbackDigest) -> str:
        result = await self._agent.run(render_digest(digest), operation_id=digest.operation_id)
        return result.output.strip()
