from ai_providers import AiAgent, AiModels

from src.agents.assessment_writer.mapper import AssessmentTextsMapper
from src.agents.assessment_writer.prompts import ASSESSMENT_INSTRUCTIONS, render_digest
from src.agents.assessment_writer.schemas import AssessmentTextsSchema
from src.domain.interfaces.ai.assessment_text_writer import IAssessmentTextWriter
from src.domain.value_objects.assessment_digest import AssessmentDigest
from src.domain.value_objects.assessment_texts import AssessmentTexts


class AssessmentTextWriter(IAssessmentTextWriter):
    def __init__(self, models: AiModels) -> None:
        self._agent: AiAgent[AssessmentDigest, AssessmentTextsSchema] = AiAgent(
            models,
            name="assessment_writer",
            instructions=ASSESSMENT_INSTRUCTIONS,
            context=render_digest,
            output_type=AssessmentTextsSchema,
            temperature=0.3,
        )

    async def write(self, digest: AssessmentDigest) -> AssessmentTexts:
        result = await self._agent.run("Write the report texts.", digest, operation_id=str(digest.state.session_id))
        return AssessmentTextsMapper.to_domain(result.output)
