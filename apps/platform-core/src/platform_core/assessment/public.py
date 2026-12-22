"""What the other modules may use from Assessment."""

from platform_core.assessment.adapters.weak_topics import WeakTopic, get_weak_topics
from platform_core.assessment.application.interfaces import IReportNotifier
from platform_core.assessment.domain.assessment import Assessment

__all__ = ["Assessment", "IReportNotifier", "WeakTopic", "get_weak_topics"]
