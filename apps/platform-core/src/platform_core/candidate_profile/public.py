"""What the other modules may use from Candidate Profile."""

from platform_core.candidate_profile.documents.snapshot import get_cv_snapshot
from platform_core.candidate_profile.entities import CvDocument
from platform_core.candidate_profile.errors import (
    CvConsentRequiredError,
    CvNotFoundError,
    CvNotReadyError,
    CvStorageError,
)
from platform_core.candidate_profile.files import export_key, find_cvs, forget_file
from platform_core.candidate_profile.interfaces import ICvStorage

__all__ = [
    "CvConsentRequiredError",
    "CvDocument",
    "CvNotFoundError",
    "CvNotReadyError",
    "CvStorageError",
    "ICvStorage",
    "export_key",
    "find_cvs",
    "forget_file",
    "get_cv_snapshot",
]
