"""The LangChain implementation of CV analysis that was replaced by libs/ai_providers, kept only for comparison."""

import asyncio
from typing import Any

from langchain_core.messages import SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from shared_models.cv.cv_data import CVData


def create_model(provider: str, model: str, api_key: str, base_url: str | None, temperature: float) -> Any:
    if provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        options = {"client_options": {"api_endpoint": base_url}, "transport": "rest"} if base_url else {}
        return ChatGoogleGenerativeAI(model=model, temperature=temperature, google_api_key=api_key, **options)
    from langchain_openai import ChatOpenAI

    if provider == "openrouter":
        base_url = base_url or "https://openrouter.ai/api/v1"
    return ChatOpenAI(model=model, temperature=temperature, api_key=api_key, base_url=base_url)


async def analyze(model: Any, system_prompt: str, content: str) -> CVData:
    prompt = ChatPromptTemplate.from_messages(
        [SystemMessage(content=system_prompt), ("user", "Resume Text:\n\n{content}")]
    )
    chain = prompt | model.with_structured_output(CVData)
    # The asynchronous Google client supports only gRPC, which the local server of compare.py does not.
    result = await asyncio.to_thread(chain.invoke, {"content": content})
    cv_data = CVData.model_validate(result)
    if not any(cv_data.model_dump().values()):
        raise ValueError("LLM response contained no CV information")
    return cv_data
