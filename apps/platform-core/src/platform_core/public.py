"""The part of the technical base that an external package may use. Business modules have their own public.py.

A closed repository depends on these names, so a change here must stay compatible.
"""

from platform_core.platform.audit.log import IAuditLog, SqlAlchemyAuditLog
from platform_core.platform.background import BackgroundTask
from platform_core.platform.clock import Clock, utc_now
from platform_core.platform.db.base import Base
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.db.workspace_isolation import (
    enter_workspace,
    isolate_by_parent,
    isolate_by_workspace,
    remove_isolation,
)
from platform_core.platform.extensions import Extension, ExtensionContext, Registration
from platform_core.platform.http.errors import ErrorResponse, ErrorTable
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox
from platform_core.platform.pagination import Cursor

__all__ = [
    "BackgroundTask",
    "Base",
    "Clock",
    "Cursor",
    "ErrorResponse",
    "ErrorTable",
    "EventHandler",
    "Extension",
    "ExtensionContext",
    "IAuditLog",
    "IOutbox",
    "Registration",
    "SqlAlchemyAuditLog",
    "SqlAlchemyOutbox",
    "SqlAlchemyUnitOfWork",
    "Subscription",
    "enter_workspace",
    "isolate_by_parent",
    "isolate_by_workspace",
    "remove_isolation",
    "utc_now",
]
