"""What the other modules may use from Candidate Profile."""

from platform_core.candidate_profile.documents.snapshot import get_cv_snapshot
from platform_core.candidate_profile.errors import CvConsentRequiredError, CvNotFoundError, CvNotReadyError

__all__ = ["CvConsentRequiredError", "CvNotFoundError", "CvNotReadyError", "get_cv_snapshot"]
