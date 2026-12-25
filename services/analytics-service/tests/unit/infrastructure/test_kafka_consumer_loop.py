from __future__ import annotations

import asyncio
from dataclasses import dataclass

from analytics.infrastructure.messaging.consumers.kafka_consumer_loop import (
    KafkaConsumerLoop,
    MessageFailed,
    MessageRejected,
    RetryPolicy,
    failure_to_exception,
)


@dataclass
class Msg:
    topic: str
    partition: int
    offset: int
    key: bytes | None
    value: bytes | None


class FakeConsumer:
    def __init__(self, messages: list[Msg], fail_start: int = 0) -> None:
        self._queue = list(messages)
        self._fail_start = fail_start
        self._last: Msg | None = None
        self.start_calls = 0
        self.stop_calls = 0
        self.commits = 0
        self.seeks: list[tuple[str, int, int]] = []

    async def start(self) -> None:
        self.start_calls += 1
        if self.start_calls <= self._fail_start:
            raise ConnectionError("kafka is not up yet")

    async def stop(self) -> None:
        self.stop_calls += 1

    async def getone(self) -> Msg:
        if self._queue:
            self._last = self._queue.pop(0)
            return self._last
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def commit(self) -> None:
        self.commits += 1

    def seek(self, tp, offset: int) -> None:
        self.seeks.append((tp.topic, tp.partition, offset))
        assert self._last is not None
        self._queue.insert(0, self._last)

    end_offset: int | None = None

    def highwater(self, tp) -> int | None:
        return self.end_offset


class FakeDeadLetters:
    def __init__(self, fail_times: int = 0) -> None:
        self.published: list[tuple[str, bytes | None, bytes | None, dict]] = []
        self._fail_times = fail_times

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def publish(self, topic, key, value, headers) -> None:
        if self._fail_times > 0:
            self._fail_times -= 1
            raise ConnectionError("dlq unavailable")
        self.published.append((topic, key, value, dict(headers)))


class ScriptedLoop(KafkaConsumerLoop):
    """``outcomes[value]`` lists what each try of that message does."""

    def __init__(self, consumer, dead_letters, outcomes) -> None:
        self.calls: list[bytes | None] = []
        self.sleeps: list[float] = []
        self._outcomes = outcomes
        super().__init__(
            bootstrap_servers="unused:9092",
            group_id="test.group",
            topics=("test.topic.v1",),
            dead_letters=dead_letters,
            retry=RetryPolicy(max_attempts=3, base_delay_s=0.1, max_delay_s=1.0),
            sleep=self._record_sleep,
            consumer_factory=lambda: consumer,
        )

    async def _record_sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await asyncio.sleep(0)

    async def process(self, topic: str, value: bytes | None) -> None:
        self.calls.append(value)
        script = self._outcomes.get(value, [])
        if script:
            error = script.pop(0)
            if error is not None:
                raise error


def _msg(value: bytes, offset: int = 7) -> Msg:
    return Msg("test.topic.v1", 0, offset, b"key-1", value)


async def _run_until(loop: ScriptedLoop, predicate, timeout: float = 2.0) -> None:
    await loop.start()

    async def _poll() -> None:
        while not predicate():
            await asyncio.sleep(0.001)

    try:
        await asyncio.wait_for(_poll(), timeout)
    finally:
        await loop.stop()


async def test_processed_message_is_committed() -> None:
    consumer, dlq = FakeConsumer([_msg(b"ok")]), FakeDeadLetters()
    loop = ScriptedLoop(consumer, dlq, {})

    await _run_until(loop, lambda: consumer.commits == 1)

    assert loop.calls == [b"ok"]
    assert dlq.published == []


async def test_transient_error_is_retried_with_backoff() -> None:
    consumer, dlq = FakeConsumer([_msg(b"m")]), FakeDeadLetters()
    loop = ScriptedLoop(consumer, dlq, {b"m": [MessageFailed("db blip"), None]})

    await _run_until(loop, lambda: consumer.commits == 1)

    assert loop.calls == [b"m", b"m"]
    assert loop.sleeps == [0.1]
    assert dlq.published == []


async def test_message_goes_to_dlq_after_max_attempts() -> None:
    consumer, dlq = FakeConsumer([_msg(b"m")]), FakeDeadLetters()
    loop = ScriptedLoop(consumer, dlq, {b"m": [RuntimeError("boom")] * 3})

    await _run_until(loop, lambda: consumer.commits == 1)

    assert loop.calls == [b"m"] * 3
    assert loop.sleeps == [0.1, 0.2]
    [(topic, key, value, headers)] = dlq.published
    assert (topic, key, value) == ("test.topic.v1.dlq", b"key-1", b"m")
    assert headers["x-original-topic"] == b"test.topic.v1"
    assert headers["x-consumer-group"] == b"test.group"
    assert headers["x-attempts"] == b"3"
    assert headers["x-error"].startswith(b"RuntimeError: boom")


async def test_malformed_message_is_not_retried() -> None:
    consumer, dlq = FakeConsumer([_msg(b"{not json")]), FakeDeadLetters()
    loop = ScriptedLoop(consumer, dlq, {b"{not json": [ValueError("bad json")]})

    await _run_until(loop, lambda: consumer.commits == 1)

    assert loop.calls == [b"{not json"]
    assert loop.sleeps == []
    assert dlq.published[0][3]["x-attempts"] == b"1"


async def test_failed_dlq_publish_rewinds_instead_of_skipping() -> None:
    consumer, dlq = FakeConsumer([_msg(b"m")]), FakeDeadLetters(fail_times=1)
    loop = ScriptedLoop(consumer, dlq, {b"m": [MessageRejected("bad")] * 2})

    await _run_until(loop, lambda: consumer.commits == 1)

    assert consumer.seeks == [("test.topic.v1", 0, 7)]
    assert loop.calls == [b"m", b"m"]
    assert len(dlq.published) == 1


async def test_keeps_reconnecting_until_kafka_is_up() -> None:
    consumer, dlq = FakeConsumer([_msg(b"ok")], fail_start=2), FakeDeadLetters()
    loop = ScriptedLoop(consumer, dlq, {})

    await _run_until(loop, lambda: consumer.commits == 1)

    assert consumer.start_calls == 3
    assert loop.sleeps == [1.0, 2.0]


async def test_stop_disconnects_the_consumer() -> None:
    consumer, dlq = FakeConsumer([]), FakeDeadLetters()
    loop = ScriptedLoop(consumer, dlq, {})

    await _run_until(loop, lambda: loop.is_connected)

    assert consumer.stop_calls == 1
    assert loop.is_connected is False


async def test_is_not_connected_while_kafka_is_down() -> None:
    consumer, dlq = FakeConsumer([], fail_start=10_000), FakeDeadLetters()
    loop = ScriptedLoop(consumer, dlq, {})

    await _run_until(loop, lambda: consumer.start_calls >= 2)

    assert loop.is_connected is False


def test_only_unexpected_failures_are_retried() -> None:
    assert isinstance(failure_to_exception("unexpected", "db down"), MessageFailed)
    for code in ("validation_error", "not_found", "conflict", "business_rule_violation"):
        error = failure_to_exception(code, "nope")
        assert isinstance(error, MessageRejected)
        assert isinstance(error, ValueError)


async def test_each_message_is_handled_under_its_envelope_trace_id() -> None:
    from analytics.kernel.tracing import current_trace_id

    seen: list[str | None] = []

    class TraceLoop(ScriptedLoop):
        async def process(self, topic: str, value: bytes | None) -> None:
            seen.append(current_trace_id())

    good = _msg(b'{"trace_id": "trace-kafka-1"}', offset=1)
    bad = _msg(b"not json", offset=2)
    consumer, dlq = FakeConsumer([good, bad]), FakeDeadLetters()
    loop = TraceLoop(consumer, dlq, {})

    await _run_until(loop, lambda: consumer.commits == 2)

    assert seen[0] == "trace-kafka-1"
    assert seen[1] is not None and len(seen[1]) == 36
    assert current_trace_id() is None


def _sample(name: str, labels: dict[str, str]) -> float:
    from analytics.infrastructure.messaging.consumers.consumer_metrics import CONSUMER_REGISTRY

    return CONSUMER_REGISTRY.get_sample_value(name, labels) or 0.0


async def test_records_outcomes_processing_time_and_lag() -> None:
    labels = {"group": "test.group", "topic": "test.topic.v1"}
    outcomes = ("processed", "retried", "dead_lettered")
    before = {
        o: _sample("kafka_consumer_messages_total", {**labels, "outcome": o}) for o in outcomes
    }
    timed_before = _sample("kafka_consumer_processing_seconds_count", labels)
    consumer = FakeConsumer([_msg(b"ok", offset=7), _msg(b"bad", offset=8)])
    consumer.end_offset = 12
    loop = ScriptedLoop(consumer, FakeDeadLetters(), {b"bad": [RuntimeError("boom")] * 3})

    await _run_until(loop, lambda: consumer.commits == 2)

    delta = {
        o: _sample("kafka_consumer_messages_total", {**labels, "outcome": o}) - before[o]
        for o in outcomes
    }
    assert delta == {"processed": 1, "retried": 2, "dead_lettered": 1}
    assert _sample("kafka_consumer_processing_seconds_count", labels) - timed_before == 2
    assert _sample("kafka_consumer_lag", {**labels, "partition": "0"}) == 3
