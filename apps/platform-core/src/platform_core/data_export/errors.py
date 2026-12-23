from platform_core.platform.http.errors import ErrorResponse, ErrorTable


class ExportNotFoundError(Exception):
    """There is no export, or the link is wrong or too old. The answer never tells which."""


class ExportNotReadyError(Exception):
    """The copy is still being made, or it could not be made."""


class ExportUnavailableError(Exception):
    """The file storage did not answer."""


EXPORT_ERRORS: ErrorTable = {
    ExportNotFoundError: ErrorResponse(404, "DATA_EXPORT_NOT_FOUND", "The copy of the data is not available"),
    ExportNotReadyError: ErrorResponse(409, "DATA_EXPORT_NOT_READY", "The copy of the data is not ready"),
    ExportUnavailableError: ErrorResponse(503, "DATA_EXPORT_UNAVAILABLE", "Try again later"),
}
