from __future__ import annotations

import asyncio

from transaction.infrastructure.messaging.outbox.outbox_relay import OutboxRelay


class FlakyBroker:
    """Refuses the first ``failures`` connections, then accepts."""

    def __init__(self, failures: int) -> None:
        self._failures = failures
        self.start_calls = 0
        self.stopped = False

    async def start(self) -> None:
        self.start_calls += 1
        if self.start_calls <= self._failures:
            raise ConnectionError("kafka not ready")

    async def stop(self) -> None:
        self.stopped = True

    async def publish(self, channel: str, key: str, envelope: dict) -> None:
        return None


class CountingRelay(OutboxRelay):
    def __init__(self, broker: FlakyBroker) -> None:
        super().__init__(session_factory=None, broker=broker, interval_ms=1)  # type: ignore[arg-type]
        self.drains = 0

    async def drain_once(self) -> bool:
        self.drains += 1
        return True


async def _wait_until(predicate, timeout: float = 2.0) -> None:
    async def _poll() -> None:
        while not predicate():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(_poll(), timeout)


async def test_relay_keeps_retrying_until_broker_is_reachable() -> None:
    broker = FlakyBroker(failures=2)
    relay = CountingRelay(broker)

    await relay.start()
    await _wait_until(lambda: relay.drains > 0)
    assert relay.is_connected is True
    await relay.stop()

    assert broker.start_calls == 3
    assert broker.stopped is True
    assert relay.is_connected is False


async def test_stop_without_connection_does_not_touch_broker() -> None:
    broker = FlakyBroker(failures=10_000)
    relay = CountingRelay(broker)

    await relay.start()
    await _wait_until(lambda: broker.start_calls > 0)
    await relay.stop()

    assert relay.drains == 0
    assert broker.stopped is False
    assert relay.is_connected is False


def test_backoff_grows_and_is_capped() -> None:
    relay = OutboxRelay(session_factory=None, broker=FlakyBroker(0), interval_ms=500)  # type: ignore[arg-type]

    assert relay._backoff(1) == 1.0
    assert relay._backoff(2) == 2.0
    assert relay._backoff(20) == 30.0
