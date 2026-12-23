"""The provider can be slow. Only the other operations with the payments of the same workspace wait for it."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from platform_core.billing.adapters.payment_lock import PARALLEL_OPERATIONS, PaymentLock
from platform_core.billing.adapters.payment_providers.local import LocalPaymentProvider
from platform_core.billing.domain.errors import PaymentBusyError
from tests.integration_tests.billing.conftest import Billing
from tests.integration_tests.billing.payments import Payments, payments, settings
from tests.integration_tests.identity.conftest import Session

__all__ = ["payments", "settings"]

type Operation = Callable[[Payments, str, Session, str], Awaitable[Any]]

OPERATIONS: dict[str, tuple[str, Operation]] = {
    "event of a plan": ("get_subscription", lambda p, acme, owner, sub: p.send(p.provider.report(sub))),
    "event of a pack": ("get_pack_payment", lambda p, acme, owner, sub: p.buy_pack(acme, owner)),
    "purchase of a pack": ("open_pack_checkout", lambda p, acme, owner, sub: p.pack_checkout(acme, owner)),
    "seats": (
        "change_seats",
        lambda p, acme, owner, sub: p.request(owner, "PUT", acme, "/seats", json={"seats": 6}),
    ),
    "cancellation": ("set_renewal", lambda p, acme, owner, sub: p.request(owner, "PUT", acme, "/cancellation")),
}


class Hang:
    """Stops the call of the provider until ``resume``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, method: str) -> None:
        self.started, self.resume = asyncio.Event(), asyncio.Event()
        original = getattr(LocalPaymentProvider, method)

        async def wait(*args: Any, **options: Any) -> Any:
            self.started.set()
            await self.resume.wait()
            return await original(*args, **options)

        monkeypatch.setattr(LocalPaymentProvider, method, wait)


@pytest.mark.parametrize("name", OPERATIONS)
async def test_interviews_are_reserved_while_the_provider_hangs(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    owner = await billing.person("alice")
    acme = await billing.organization(owner, seats=None)
    subscription_id = await payments.buy(acme, owner, "team", 5)
    method, operation = OPERATIONS[name]
    hang = Hang(monkeypatch, method)
    running = asyncio.ensure_future(operation(payments, acme, owner, subscription_id))
    await asyncio.wait_for(hang.started.wait(), 5)
    reservation = await asyncio.wait_for(payments.usage.reserve(acme), 5)
    await asyncio.wait_for(payments.usage.settle(reservation.operation_id), 5)
    assert not running.done()
    hang.resume.set()
    await running


async def test_a_plan_checkout_does_not_stop_the_interviews(
    billing: Billing, payments: Payments, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await billing.person("alice")
    personal = await billing.personal(alice)
    hang = Hang(monkeypatch, "open_plan_checkout")
    running = asyncio.ensure_future(payments.checkout(personal, alice))
    await asyncio.wait_for(hang.started.wait(), 5)
    await asyncio.wait_for(payments.usage.reserve(personal), 5)
    hang.resume.set()
    await running


async def test_the_lock_is_shared_between_processes_and_does_not_leak(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first, second = PaymentLock(session_factory), PaymentLock(session_factory, wait_seconds=0.2)
    workspace_id, other_id = uuid4(), uuid4()
    async with first.hold(workspace_id) as unit_of_work:
        # The lock outlives the transactions of the operation.
        for _ in range(2):
            async with unit_of_work() as uow:
                assert not await uow.payments.is_processed("evt_1")
        with pytest.raises(PaymentBusyError):
            async with second.hold(workspace_id):
                pass
        async with second.hold(other_id):
            pass
    with pytest.raises(RuntimeError):
        async with first.hold(workspace_id):
            raise RuntimeError
    async with second.hold(workspace_id):
        pass


async def test_many_waiting_operations_leave_connections_for_the_others(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    lock = PaymentLock(session_factory)
    done: list[UUID] = []

    async def operate(workspace_id: UUID) -> None:
        async with lock.hold(workspace_id) as unit_of_work, unit_of_work() as uow:
            await uow.payments.is_processed("evt_1")
            await asyncio.sleep(0.02)
            assert session_factory.kw["bind"].pool.checkedout() <= PARALLEL_OPERATIONS
            done.append(workspace_id)

    same = uuid4()
    await asyncio.gather(*(operate(item) for item in [same] * 15 + [uuid4() for _ in range(15)]))
    assert len(done) == 30
