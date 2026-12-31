from datetime import timedelta
from uuid import UUID

from platform_core.candidate_profile.entities import CvFile
from platform_core.candidate_profile.errors import (
    CvFileEmptyError,
    CvFileTooLargeError,
    CvInvalidPdfError,
    CvUnsupportedTypeError,
)

MAX_CVS_IN_WORKSPACE = 5
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILENAME_LENGTH = 255

# A CV that waits longer is sent to the worker again, at most MAX_ANALYSIS_REPEATS times.
ANALYSIS_TIMEOUT = timedelta(minutes=15)
MAX_ANALYSIS_REPEATS = 2
ANALYSIS_TIMEOUT_CODE = "ANALYSIS_TIMEOUT"

# The results hold the data of the CV, so no queue keeps them longer.
RESULT_LIFETIME = timedelta(days=7)

OBJECT_PREFIX = "cvs/"
# A file without a record is only deleted when its upload cannot be running any more.
ORPHAN_AGE = timedelta(days=1)


def build_user_prefix(user_id: UUID) -> str:
    """All files of a person lie under it."""
    return f"{OBJECT_PREFIX}{user_id}/"


def build_object_key(user_id: UUID, correlation_id: UUID) -> str:
    return f"{build_user_prefix(user_id)}{correlation_id}.pdf"


def check_file(file: CvFile) -> None:
    """Only the beginning is checked here. The worker reports a damaged file with the same code INVALID_PDF."""
    if file.content_type != "application/pdf":
        raise CvUnsupportedTypeError()
    if not file.content:
        raise CvFileEmptyError()
    if len(file.content) > MAX_FILE_BYTES:
        raise CvFileTooLargeError()
    if not file.content.startswith(b"%PDF-"):
        raise CvInvalidPdfError()


def clean_filename(filename: str | None) -> str | None:
    """PostgreSQL cannot store the NUL character."""
    return (filename or "").replace("\x00", "").strip()[:MAX_FILENAME_LENGTH] or None
