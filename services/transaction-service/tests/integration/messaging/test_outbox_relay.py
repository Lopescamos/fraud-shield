from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from transaction.infrastructure.messaging.outbox.outbox_persistence_entity import (
    OutboxPersistenceEntity,
)
from transaction.infrastructure.messaging.outbox.outbox_relay import OutboxRelay

pytestmark = pytest.mark.integration


class FakeBroker:
    def __init__(self, fail_on: set[str] | None = None) -> None:
        self.published: list[tuple[str, str, dict]] = []
        self._fail_on = fail_on or set()

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def publish(self, channel: str, key: str, envelope: dict) -> None:
        if key in self._fail_on:
            raise ConnectionError("broker unavailable")
        self.published.append((channel, key, envelope))


async def _reset_and_seed(session_factory, keys: list[str]) -> None:
    async with session_factory() as session:
        async with session.begin():
            await session.execute(delete(OutboxPersistenceEntity))
            for key in keys:
                session.add(
                    OutboxPersistenceEntity(
                        message_id=uuid4(),
                        channel="transactions.received.v1",
                        message_key=key,
                        message_type="TransactionReceivedV1",
                        schema_version=1,
                        payload={"key": key},
                    )
                )


async def _rows(session_factory) -> dict[str, OutboxPersistenceEntity]:
    async with session_factory() as session:
        rows = (await session.execute(select(OutboxPersistenceEntity))).scalars().all()
        return {row.message_key: row for row in rows}


async def test_publishes_pending_rows_in_order_and_marks_them(session_factory) -> None:
    await _reset_and_seed(session_factory, ["k1", "k2", "k3"])
    broker = FakeBroker()

    ok = await OutboxRelay(session_factory, broker).drain_once()

    assert ok is True
    assert [key for _, key, _ in broker.published] == ["k1", "k2", "k3"]
    assert broker.published[0] == ("transactions.received.v1", "k1", {"key": "k1"})
    rows = await _rows(session_factory)
    assert {row.status for row in rows.values()} == {"PUBLISHED"}
    assert all(row.published_at is not None for row in rows.values())


async def test_publish_error_stops_batch_and_counts_attempt(session_factory) -> None:
    await _reset_and_seed(session_factory, ["k1", "k2", "k3"])
    broker = FakeBroker(fail_on={"k2"})

    ok = await OutboxRelay(session_factory, broker).drain_once()

    assert ok is False
    assert [key for _, key, _ in broker.published] == ["k1"]
    rows = await _rows(session_factory)
    assert rows["k1"].status == "PUBLISHED"
    assert (rows["k2"].status, rows["k2"].attempts) == ("PENDING", 1)
    assert (rows["k3"].status, rows["k3"].attempts) == ("PENDING", 0)


async def test_row_is_failed_after_max_attempts_and_relay_moves_on(
    session_factory,
) -> None:
    await _reset_and_seed(session_factory, ["k1", "k2"])
    relay = OutboxRelay(session_factory, FakeBroker(fail_on={"k1"}), max_attempts=2)

    assert await relay.drain_once() is False
    assert await relay.drain_once() is False
    rows = await _rows(session_factory)
    assert (rows["k1"].status, rows["k1"].attempts) == ("FAILED", 2)

    healthy = FakeBroker()
    assert await OutboxRelay(session_factory, healthy).drain_once() is True
    assert [key for _, key, _ in healthy.published] == ["k2"]
