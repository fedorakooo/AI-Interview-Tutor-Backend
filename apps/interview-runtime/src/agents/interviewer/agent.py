from collections.abc import AsyncGenerator

from ai_providers import AiAgent, AiModels

from src.agents.interviewer.prompts import INTERVIEWER_INSTRUCTIONS, render_interviewer_context
from src.domain.interfaces.ai.interviewer_agent import IInterviewerAgent
from src.domain.value_objects.interviewer_request import InterviewerRequest


class InterviewerAgent(IInterviewerAgent):
    def __init__(self, models: AiModels) -> None:
        self._agent: AiAgent[InterviewerRequest, str] = AiAgent(
            models,
            name="interviewer",
            instructions=INTERVIEWER_INSTRUCTIONS,
            context=render_interviewer_context,
            output_type=str,
            temperature=0.6,
        )

    async def stream_message(self, request: InterviewerRequest) -> AsyncGenerator[str, None]:
        prompt = "Write the next interviewer message."
        async with self._agent.stream_text(prompt, request, operation_id=request.operation_id) as deltas:
            async for delta in deltas:
                yield delta
