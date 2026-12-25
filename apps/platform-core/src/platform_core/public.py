from platform_core.platform.db.base import Base
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.extensions import Extension, ExtensionContext, Registration
from platform_core.platform.http.errors import ErrorResponse, ErrorTable
from platform_core.platform.messaging.consumer import EventHandler, Subscription
from platform_core.platform.messaging.interfaces import IOutbox
from platform_core.platform.messaging.outbox import SqlAlchemyOutbox

# External extensions rely on these exports remaining backwards compatible.
__all__ = [
    "Base",
    "ErrorResponse",
    "ErrorTable",
    "EventHandler",
    "Extension",
    "ExtensionContext",
    "IOutbox",
    "Registration",
    "SqlAlchemyOutbox",
    "SqlAlchemyUnitOfWork",
    "Subscription",
]
