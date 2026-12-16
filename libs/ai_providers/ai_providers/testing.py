"""A fake of the configured models for the tests of agents. It replaces only the provider, not the agent."""

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

from pydantic import BaseModel
from pydantic_ai import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from ai_providers.errors import AiError
from ai_providers.models import AiModels, ConfiguredModel
from ai_providers.settings import AiProviderSettings
from ai_providers.usage import IUsageRecorder, ModelCall

# An object is a structured reply, a string is a text, a list is a streamed text that may end with an error.
type FakeReply = dict[str, Any] | BaseModel | str | Sequence[str | AiError] | AiError


class FakeUsageRecorder(IUsageRecorder):
    def __init__(self) -> None:
        self.calls: list[ModelCall] = []

    def record(self, call: ModelCall) -> None:
        self.calls.append(call)


class FakeAiModels(AiModels):
    """Gives scripted replies in order. Each argument is the script of one model, first of the primary one."""

    def __init__(self, *scripts: Sequence[FakeReply]) -> None:
        self.recorder: FakeUsageRecorder = FakeUsageRecorder()
        super().__init__([], AiProviderSettings(_env_file=None), self.recorder)
        self._scripts = [list(script) for script in scripts]
        self.prompts: list[str] = []

    def _create(self) -> list[ConfiguredModel]:
        return [
            ConfiguredModel("fake", f"fake-{index}", self._fake(f"fake-{index}", script))
            for index, script in enumerate(self._scripts, start=1)
        ]

    def _fake(self, name: str, script: list[FakeReply]) -> FunctionModel:
        def take(messages: list[ModelMessage], info: AgentInfo) -> FakeReply:
            self.prompts.append(f"{info.instructions or ''}\n\n{messages}")
            if not script:
                raise AssertionError(f"The model {name} has no reply left")
            return script.pop(0)

        def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            value = take(messages, info)
            if isinstance(value, AiError):
                raise value
            if isinstance(value, BaseModel):
                value = value.model_dump(mode="json")
            if isinstance(value, dict):
                if info.output_tools:
                    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, value)])
                return ModelResponse(parts=[TextPart(json.dumps(value))])
            return ModelResponse(parts=[TextPart(value if isinstance(value, str) else "".join(map(str, value)))])

        async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
            value = take(messages, info)
            for item in [value] if isinstance(value, str | AiError) else value:
                if isinstance(item, AiError):
                    raise item
                yield str(item)

        return FunctionModel(reply, stream_function=stream, model_name=name)
