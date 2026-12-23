"""What the other modules and an extension may use from Notifications."""

from platform_core.notifications.preferences import NotificationPreferences, get_preferences
from platform_core.notifications.workspace_emails import IWorkspaceEmails

__all__ = ["IWorkspaceEmails", "NotificationPreferences", "get_preferences"]
