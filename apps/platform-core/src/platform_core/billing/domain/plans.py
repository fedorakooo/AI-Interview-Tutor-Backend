from dataclasses import dataclass
from enum import StrEnum


class Plan(StrEnum):
    TRIAL = "trial"
    PRO = "pro"
    TEAM_PILOT = "team_pilot"
    TEAM = "team"

    @property
    def is_for_organizations(self) -> bool:
        return self in (Plan.TEAM_PILOT, Plan.TEAM)


@dataclass(frozen=True)
class PlanLimits:
    """The numbers of the plans. They come from the configuration."""

    trial_interviews: int
    pro_interviews: int
    team_pilot_interviews: int
    team_pilot_seats: int
    team_pilot_days: int
    team_interviews_per_seat: int
    trial_quizzes: int
    pro_quizzes: int
    team_pilot_quizzes: int
    team_quizzes_per_seat: int


@dataclass(frozen=True)
class PlanPrice:
    """``amount`` is in the smallest unit of the currency, and it is only for display."""

    price_id: str
    amount: int
    currency: str


@dataclass(frozen=True)
class InterviewLimit:
    """``is_monthly`` is False when the interviews are given once for the whole plan."""

    amount: int
    is_monthly: bool
