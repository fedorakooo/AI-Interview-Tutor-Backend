from abc import ABC, abstractmethod

from shared_models.cv.cv_data import CVData


class ICVAnalyzer(ABC):
    """Interface defining a CV analyzer."""

    @abstractmethod
    async def analyze(self, content: str, operation_id: str) -> CVData:
        """
        Analyzes the raw text content of a resume.

        Raises:
            LLMRateLimitError: If a limit of the LLM provider is reached.
            TransientAnalysisError: If the LLM provider does not answer.
            LLMParseError: If there is no valid CV data for any other reason.
        """
        pass
