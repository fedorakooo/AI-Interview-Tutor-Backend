from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class PaymentCustomerORM(Base):
    """The customer of the provider that pays for a workspace. It holds no name, address or card."""

    __tablename__ = "payment_customers"

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaymentCheckoutORM(Base):
    """There is no foreign key, because the page must be closed after its workspace was deleted."""

    __tablename__ = "payment_checkouts"
    __table_args__ = (
        CheckConstraint("kind IN ('plan', 'pack')", name="ck_payment_checkouts_kind"),
        Index("ix_payment_checkouts_workspace_id", "workspace_id"),
    )

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaidSubscriptionORM(Base):
    """A copy of a subscription of the provider.

    There is no foreign key, because the copy must outlive a deleted workspace until its subscription is cancelled.
    """

    __tablename__ = "paid_subscriptions"
    __table_args__ = (
        CheckConstraint("plan IN ('pro', 'team')", name="ck_paid_subscriptions_plan"),
        CheckConstraint(
            "status IN ('pending', 'active', 'past_due', 'ended', 'expired')", name="ck_paid_subscriptions_status"
        ),
        CheckConstraint("seats > 0", name="ck_paid_subscriptions_seats"),
        Index("ix_paid_subscriptions_workspace_id", "workspace_id"),
    )

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(255))
    workspace_id: Mapped[UUID]
    plan: Mapped[str] = mapped_column(String(16))
    seats: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    paid_period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cancels_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_unpaid: Mapped[bool] = mapped_column(server_default=text("false"))
    overdue_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pending_seats: Mapped[int | None]
    pending_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PaymentEventORM(Base):
    """The primary key lets every event of the provider be processed once. The content is not stored."""

    __tablename__ = "payment_events"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    type: Mapped[str] = mapped_column(String(128))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaymentIssueORM(Base):
    """There are no foreign keys, because an issue about money outlives the workspace and the administrator."""

    __tablename__ = "payment_issues"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('subscription_mismatch', 'duplicate_subscription', 'unknown_plan', 'pack_mismatch',"
            " 'pack_refund_shortfall', 'pack_without_workspace', 'subscription_without_workspace',"
            " 'manual_plan_conflict', 'wrong_plan', 'payment_dispute',"
            " 'seats_not_restored')",
            name="ck_payment_issues_kind",
        ),
        Index(
            "uq_payment_issues_open", "kind", "external_id", unique=True, postgresql_where=text("resolved_at IS NULL")
        ),
        Index("ix_payment_issues_created_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(255))
    workspace_id: Mapped[UUID | None]
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Empty when the problem disappeared by itself.
    resolved_by: Mapped[UUID | None]


class InterviewPackORM(Base):
    """There is no check of the counters against ``interviews``, for the same reasons as in ``usage_periods``."""

    __tablename__ = "interview_packs"
    __table_args__ = (
        CheckConstraint("interviews > 0 AND used >= 0 AND reserved >= 0", name="ck_interview_packs_counters"),
        CheckConstraint("refunded BETWEEN 0 AND interviews", name="ck_interview_packs_refunded"),
        CheckConstraint("expires_at > purchased_at", name="ck_interview_packs_dates"),
        Index("ix_interview_packs_workspace_id_expires_at", "workspace_id", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # One payment gives one pack.
    payment_id: Mapped[str] = mapped_column(String(255), unique=True)
    interviews: Mapped[int]
    refunded: Mapped[int] = mapped_column(server_default=text("0"))
    used: Mapped[int] = mapped_column(server_default=text("0"))
    reserved: Mapped[int] = mapped_column(server_default=text("0"))
    purchased_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
