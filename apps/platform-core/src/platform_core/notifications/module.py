"""Wires the module by hand. Core decides who gets an email, and the notification worker only delivers it."""

from dataclasses import dataclass

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.assessment.public import IReportNotifier
from platform_core.billing.public import IPlanNotifier
from platform_core.config import Settings
from platform_core.notifications.finished_assessments import NotifyAboutFinishedAssessment
from platform_core.notifications.invitations import InvitationEmails
from platform_core.notifications.plans import PlanEmails
from platform_core.notifications.preferences import create_preferences_router
from platform_core.notifications.reports import ReportEmails
from platform_core.notifications.workspace_emails import IWorkspaceEmails, WorkspaceEmails
from platform_core.platform.db.unit_of_work import SqlAlchemyUnitOfWork
from platform_core.platform.messaging.consumer import Subscription
from platform_core.workspaces.public import IInvitationSender


@dataclass(frozen=True)
class NotificationsModule:
    router: APIRouter
    subscription: Subscription
    invitation_sender: IInvitationSender
    plan_notifier: IPlanNotifier
    report_notifier: IReportNotifier
    workspace_emails: IWorkspaceEmails


def build_notifications(settings: Settings, session_factory: async_sessionmaker[AsyncSession]) -> NotificationsModule:
    email_queue = settings.rabbitmq.send_email_queue_name
    router = APIRouter(prefix="/api/v1")
    router.include_router(create_preferences_router(lambda: SqlAlchemyUnitOfWork(session_factory)))
    return NotificationsModule(
        router=router,
        subscription=Subscription(
            settings.rabbitmq.notifications_queue_name, (NotifyAboutFinishedAssessment(email_queue).handler(),)
        ),
        invitation_sender=InvitationEmails(email_queue, settings.frontend.workspace_invitation_url),
        plan_notifier=PlanEmails(email_queue, settings.frontend.workspace_plan_url),
        report_notifier=ReportEmails(email_queue, settings.frontend.interview_report_url),
        workspace_emails=WorkspaceEmails(email_queue),
    )
