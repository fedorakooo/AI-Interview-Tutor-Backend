from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.platform.db.base import Base


class SubscriptionORM(Base):
    """The primary key allows one subscription in a workspace, and a deferred key of ``workspaces`` requires it."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("plan IN ('trial', 'pro', 'team_pilot', 'team')", name="ck_subscriptions_plan"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_subscriptions_status"),
        CheckConstraint("(status = 'active') = (plan IS NOT NULL)", name="ck_subscriptions_active_plan"),
        CheckConstraint("(plan IS NULL) = (seats IS NULL)", name="ck_subscriptions_plan_seats"),
        CheckConstraint("seats > 0", name="ck_subscriptions_seats"),
        CheckConstraint("(plan IS NULL) = (period_start IS NULL)", name="ck_subscriptions_plan_period"),
        CheckConstraint("period_end > period_start", name="ck_subscriptions_period"),
        CheckConstraint(
            "(plan IS NOT DISTINCT FROM 'team') = (interviews_per_seat IS NOT NULL)",
            name="ck_subscriptions_interviews_per_seat",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    plan: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seats: Mapped[int | None]
    interviews_per_seat: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PlanRequestORM(Base):
    """``resolved_by`` has no foreign key, because the answer outlives the account of the administrator."""

    __tablename__ = "plan_requests"
    __table_args__ = (
        CheckConstraint("requested_plan IN ('pro', 'team_pilot', 'team')", name="ck_plan_requests_requested_plan"),
        CheckConstraint("status IN ('open', 'approved', 'cancelled')", name="ck_plan_requests_status"),
        CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL) AND (status = 'open') = (resolved_by IS NULL)",
            name="ck_plan_requests_resolution",
        ),
        Index(
            "uq_plan_requests_open",
            "workspace_id",
            "requested_plan",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_plan_requests_workspace_id", "workspace_id"),
        Index("ix_plan_requests_status_created_at", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    requested_plan: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_by: Mapped[UUID | None]
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
