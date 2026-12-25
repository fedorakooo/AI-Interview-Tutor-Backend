from pydantic_ai import exceptions as sdk

from ai_providers.usage import ModelCall


class AiError(Exception):
    """Base for failures of a model call.

    The message never contains the text of a request or a reply, so it is safe to log.
    """

    code = "AI_ERROR"
    retryable = False

    def __init__(self, message: str = "") -> None:
        super().__init__(message or self.code)
        self.calls: tuple[ModelCall, ...] = ()


class AiRateLimitError(AiError):
    """Raised when the provider limits the rate of requests."""

    code = "AI_RATE_LIMIT"
    retryable = True


class AiQuotaExceededError(AiError):
    """Raised when the quota or the balance of the provider account is used up."""

    code = "AI_QUOTA_EXCEEDED"


class AiTimeoutError(AiError):
    """Raised when the provider does not answer in time."""

    code = "AI_TIMEOUT"
    retryable = True


class AiUnavailableError(AiError):
    """Raised when the provider cannot be reached or fails with a server error."""

    code = "AI_UNAVAILABLE"
    retryable = True


class AiConfigurationError(AiError):
    """Raised when a model, a key or access to a model is not set up correctly."""

    code = "AI_CONFIGURATION"


class AiRequestRejectedError(AiError):
    """Raised when the provider rejects a request. The reason can be its form, for example the output schema."""

    code = "AI_REQUEST_REJECTED"


class AiOutputError(AiError):
    """Raised when the reply of a model is empty, blocked or does not match the output schema."""

    code = "AI_INVALID_OUTPUT"


# The first match wins, so a subclass comes before its base.
_ERROR_CLASSES: tuple[tuple[type[Exception], type[AiError]], ...] = (
    (sdk.ModelRateLimitError, AiRateLimitError),
    (sdk.ModelQuotaExceededError, AiQuotaExceededError),
    (sdk.ModelRequestTimeout, AiTimeoutError),
    (sdk.ModelTimeoutError, AiTimeoutError),
    (sdk.ModelUnavailableError, AiUnavailableError),
    (sdk.ModelServerError, AiUnavailableError),
    (sdk.ModelConnectionError, AiUnavailableError),
    (sdk.ModelAuthenticationError, AiConfigurationError),
    (sdk.ModelNotFoundError, AiConfigurationError),
    (sdk.ModelRequestRejectedError, AiRequestRejectedError),
    (sdk.UnexpectedModelBehavior, AiOutputError),
    (sdk.ModelAPIError, AiUnavailableError),
    (sdk.UserError, AiConfigurationError),
)


def to_ai_error(error: BaseException) -> AiError | None:
    """Translate an error of the SDK by its type, or return None when it did not come from a model call."""
    if isinstance(error, AiError):
        return error
    if isinstance(error, sdk.FallbackExceptionGroup):
        translated = [item for item in map(to_ai_error, error.exceptions) if item is not None]
        # All models failed. A temporary failure says more about what to do next than a permanent one.
        return next((item for item in translated if item.retryable), translated[-1] if translated else None)
    for sdk_class, ai_class in _ERROR_CLASSES:
        if isinstance(error, sdk_class):
            return ai_class(_describe(error))
    return None


def _describe(error: Exception) -> str:
    # The message and the body of an SDK error can quote the request or the reply, so they are left out.
    parts = [type(error).__name__]
    if isinstance(error, sdk.ModelAPIError):
        parts.append(f"model={error.model_name}")
    if isinstance(error, sdk.ModelHTTPError):
        parts.append(f"status={error.status_code}")
    return " ".join(parts)
