from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic_ai import Agent, ModelSettings, NativeOutput, RunContext, ToolOutput

from ai_providers.errors import to_ai_error
from ai_providers.models import AiModels, Operation
from ai_providers.usage import ModelCall


class OutputMode(StrEnum):
    """How a structured reply is requested: as a call of an output tool, or as a reply with a strict JSON schema.

    With a strict schema the provider itself keeps the reply valid. Anthropic refuses a strict schema with many optional
    fields, so a large one needs TOOL, where an invalid reply is possible and is requested again.
    """

    TOOL = "tool"
    JSON_SCHEMA = "json_schema"


@dataclass(frozen=True)
class AiResult[OutputT]:
    output: OutputT
    calls: tuple[ModelCall, ...]


class TextStream:
    """Text deltas of one reply. The calls are complete after the stream is closed."""

    def __init__(self, deltas: AsyncIterator[str], operation: Operation) -> None:
        self._deltas = deltas
        self._operation = operation

    def __aiter__(self) -> AsyncIterator[str]:
        return self._deltas

    @property
    def calls(self) -> tuple[ModelCall, ...]:
        return tuple(self._operation.calls)


class AiAgent[DepsT, OutputT]:
    """Runs one prompt on the configured models and reports every model call.

    All failures of a call are raised as AiError with the calls made so far. A run moves to the next model only
    before the first text of a stream, so a stream never repeats text.
    """

    def __init__(
        self,
        models: AiModels,
        *,
        name: str,
        instructions: str,
        output_type: type[OutputT],
        temperature: float,
        context: Callable[[DepsT], str] | None = None,
        output_mode: OutputMode = OutputMode.TOOL,
        output_retries: int = 1,
    ) -> None:
        self._models = models
        self._name = name
        output: Any = output_type
        if output_mode == OutputMode.JSON_SCHEMA:
            output = NativeOutput(output_type, strict=True)
        elif output_type is not str:
            # For a bare type the SDK can choose a native JSON schema instead of a tool.
            output = ToolOutput(output_type, strict=False)
        self._agent: Agent[DepsT, OutputT] = Agent(
            name=name,
            output_type=output,
            instructions=instructions,
            model_settings=ModelSettings(temperature=temperature),
            retries=output_retries,
        )
        if context is not None:

            @self._agent.instructions
            def render(ctx: RunContext[DepsT]) -> str:
                return context(ctx.deps)

    async def run(
        self,
        prompt: str,
        deps: DepsT | None = None,
        *,
        operation_id: str | None = None,
        calls: list[ModelCall] | None = None,
    ) -> AiResult[OutputT]:
        """``calls`` receives every call as soon as it ends, so the caller keeps them when it cancels the run."""
        operation = self._create_operation(operation_id)
        if calls is not None:
            operation.calls = calls
        try:
            result = await self._agent.run(
                prompt,
                deps=deps,
                model=self._models.create_for_operation(operation),
                model_settings=self._models.build_call_settings(stream=False),
            )
        except Exception as exc:
            self._raise_translated(exc, operation)
            raise
        return AiResult(result.output, tuple(operation.calls))

    @asynccontextmanager
    async def stream_text(
        self, prompt: str, deps: DepsT | None = None, *, operation_id: str | None = None
    ) -> AsyncGenerator[TextStream]:
        operation = self._create_operation(operation_id)
        try:
            async with self._agent.run_stream(
                prompt,
                deps=deps,
                model=self._models.create_for_operation(operation),
                model_settings=self._models.build_call_settings(stream=True),
            ) as result:
                # By default the SDK collects text for 0.1 s before it passes it on, also the first words of a reply.
                async with aclosing(result.stream_text(delta=True, debounce_by=None)) as deltas:
                    yield TextStream(deltas, operation)
        except Exception as exc:
            self._raise_translated(exc, operation)
            raise

    def _create_operation(self, operation_id: str | None) -> Operation:
        return Operation(id=operation_id or str(uuid4()), agent=self._name, recorder=self._models.recorder)

    @staticmethod
    def _raise_translated(exc: Exception, operation: Operation) -> None:
        if (error := to_ai_error(exc)) is not None:
            error.calls = tuple(operation.calls)
            # The original error can quote a prompt or a reply, so it must not reach a traceback in the logs.
            raise error from None
