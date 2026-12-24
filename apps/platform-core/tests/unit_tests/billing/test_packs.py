from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from platform_core.billing.domain.packs import InterviewPack, PackPayment, choose_pack

NOW = datetime(2026, 12, 23, tzinfo=UTC)
PAYMENT = PackPayment("pi_1", uuid4(), 10, 90, True, NOW, amount=900, refunded_amount=0)


@pytest.mark.parametrize(
    ("refunded", "interviews"), [(0, 0), (1, 1), (90, 1), (91, 2), (899, 10), (900, 10), (950, 10)]
)
def test_a_partly_refunded_interview_is_taken_back(refunded: int, interviews: int) -> None:
    assert replace(PAYMENT, refunded_amount=refunded).refunded_interviews == interviews


def test_a_pack_is_what_was_sold() -> None:
    pack = InterviewPack.buy(PAYMENT)
    assert (pack.payment_id, pack.interviews, pack.available) == ("pi_1", 10, 10)
    assert (pack.purchased_at, pack.expires_at) == (NOW, NOW + timedelta(days=90))


def test_the_balance_is_never_negative() -> None:
    pack = InterviewPack.buy(PAYMENT)
    pack.used, pack.reserved = 6, 1
    assert (pack.available, pack.shortfall) == (3, 0)
    pack.refunded = 5
    assert (pack.available, pack.shortfall) == (0, 2)


def test_the_nearest_end_goes_first() -> None:
    late, soon, empty = InterviewPack.buy(PAYMENT), InterviewPack.buy(PAYMENT), InterviewPack.buy(PAYMENT)
    soon.expires_at -= timedelta(days=1)
    empty.expires_at, empty.used = NOW, 10
    assert choose_pack([late, soon, empty], 1) is soon
    assert choose_pack([empty], 1) is None
    assert choose_pack([], 1) is None
