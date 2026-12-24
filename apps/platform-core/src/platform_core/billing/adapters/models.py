from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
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
    # The online subscription that gave the plan. It is empty when the platform team gave it.
    paid_subscription_id: Mapped[str | None] = mapped_column(ForeignKey("paid_subscriptions.id"))
    # The end of the plan that the owner and the admins were already told about.
    end_notice_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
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


class UsagePeriodORM(Base):
    """The unique constraint lets parallel requests create a period only once.

    There is no check of ``used + reserved`` against the limit, because an interview that was reported late is charged
    even when its place was given to another one.
    """

    __tablename__ = "usage_periods"
    __table_args__ = (
        CheckConstraint("plan IN ('trial', 'pro', 'team_pilot', 'team')", name="ck_usage_periods_plan"),
        CheckConstraint("ends_at > starts_at", name="ck_usage_periods_dates"),
        CheckConstraint("(plan IN ('trial', 'team_pilot')) = (ends_at IS NULL)", name="ck_usage_periods_one_time_plan"),
        CheckConstraint("interview_limit >= 0 AND used >= 0 AND reserved >= 0", name="ck_usage_periods_counters"),
        CheckConstraint("notified_percent IN (0, 80, 100)", name="ck_usage_periods_notified_percent"),
        UniqueConstraint("workspace_id", "plan", "starts_at", name="uq_usage_periods_start"),
        # Nobody gets the trial again, whatever happens to the dates of the subscription.
        Index("uq_usage_periods_trial", "workspace_id", unique=True, postgresql_where=text("plan = 'trial'")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    plan: Mapped[str] = mapped_column(String(16))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    interview_limit: Mapped[int]
    used: Mapped[int] = mapped_column(server_default=text("0"))
    reserved: Mapped[int] = mapped_column(server_default=text("0"))
    notified_percent: Mapped[int] = mapped_column(server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class UsageReservationORM(Base):
    """The period names the workspace, so the deletion of a workspace locks the periods before the reservations."""

    __tablename__ = "usage_reservations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('reserved', 'settled', 'released', 'refunded')", name="ck_usage_reservations_status"
        ),
        CheckConstraint("amount > 0", name="ck_usage_reservations_amount"),
        UniqueConstraint("operation_id", name="uq_usage_reservations_operation_id"),
        Index("ix_usage_reservations_period_id", "period_id"),
        Index("ix_usage_reservations_pack_id", "pack_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    operation_id: Mapped[UUID]
    period_id: Mapped[UUID] = mapped_column(ForeignKey("usage_periods.id", ondelete="CASCADE"))
    # The interview is counted in this pack and not in the period.
    pack_id: Mapped[UUID | None] = mapped_column(ForeignKey("interview_packs.id", ondelete="CASCADE"))
    amount: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class QuizUseORM(Base):
    """A quiz that counts in a period. There is no key of the quiz, because its use outlives the deleted quiz."""

    __tablename__ = "quiz_uses"
    __table_args__ = (Index("ix_quiz_uses_period_id", "period_id"),)

    quiz_id: Mapped[UUID] = mapped_column(primary_key=True)
    period_id: Mapped[UUID] = mapped_column(ForeignKey("usage_periods.id", ondelete="CASCADE"))
    is_returned: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CreditLedgerORM(Base):
    """Append-only: a trigger refuses every other change, and the role of the application has no right to make it.

    There are no foreign keys, because the cost outlives a deleted workspace. An entry names no person.
    """

    __tablename__ = "credit_ledger"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('interview_settled', 'interview_refunded', 'model_usage')", name="ck_credit_ledger_kind"
        ),
        CheckConstraint(
            "CASE kind WHEN 'interview_settled' THEN interviews > 0 WHEN 'interview_refunded' THEN interviews < 0"
            " ELSE interviews = 0 END",
            name="ck_credit_ledger_interviews",
        ),
        CheckConstraint(
            "kind = 'model_usage' OR (period_id IS NOT NULL AND operation_id IS NOT NULL)",
            name="ck_credit_ledger_interview_period",
        ),
        CheckConstraint(
            "(kind = 'model_usage') = (provider IS NOT NULL AND model IS NOT NULL)", name="ck_credit_ledger_model"
        ),
        CheckConstraint("unpriced = (amount_microdollars IS NULL)", name="ck_credit_ledger_unpriced"),
        UniqueConstraint("entry_id", name="uq_credit_ledger_entry_id"),
        Index("ix_credit_ledger_period_id", "period_id"),
        Index("ix_credit_ledger_pack_id", "pack_id"),
        Index("ix_credit_ledger_workspace_id", "workspace_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    entry_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(32))
    workspace_id: Mapped[UUID]
    period_id: Mapped[UUID | None]
    pack_id: Mapped[UUID | None]
    operation_id: Mapped[UUID | None]
    interviews: Mapped[int] = mapped_column(server_default=text("0"))
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    amount_microdollars: Mapped[int | None] = mapped_column(BigInteger)
    unpriced: Mapped[bool] = mapped_column(server_default=text("false"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelPriceORM(Base):
    """A price in microdollars for a million tokens. It applies until the next price of the same model starts."""

    __tablename__ = "model_prices"
    __table_args__ = (CheckConstraint("input_price >= 0 AND output_price >= 0", name="ck_model_prices_values"),)

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    model: Mapped[str] = mapped_column(String(128), primary_key=True)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    input_price: Mapped[int] = mapped_column(BigInteger)
    output_price: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
