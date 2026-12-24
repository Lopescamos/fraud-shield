from __future__ import annotations

import json
from uuid import uuid4

import pytest

from analytics.infrastructure.messaging.consumers.event_dispatcher_consumer import (
    GROUP_ALERTS,
    GROUP_RECEIVED,
    GROUP_SCORED,
    EventDispatcherConsumer,
)
from analytics.infrastructure.messaging.consumers.kafka_consumer_loop import (
    MessageFailed,
)
from analytics.kernel.application.result import ApplicationError, Failure, Success


class FakeProjectionService:
    def __init__(self, result=None) -> None:
        self.calls: list[tuple[str, object, str]] = []
        self._result = result or Success(None)

    async def _record(self, name, input_, group):
        self.calls.append((name, input_, group))
        return self._result

    async def on_transaction_received(self, input_, group):
        return await self._record("received", input_, group)

    async def on_transaction_scored(self, input_, group):
        return await self._record("scored", input_, group)

    async def on_alert_raised(self, input_, group):
        return await self._record("raised", input_, group)

    async def on_alert_resolved(self, input_, group):
        return await self._record("resolved", input_, group)


class NoDeadLetters:
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish(self, topic, key, value, headers) -> None: ...


def _envelope(message_type: str, payload: dict) -> bytes:
    return json.dumps(
        {
            "message_id": str(uuid4()),
            "message_type": message_type,
            "schema_version": 1,
            "occurred_at": "2026-12-24T10:00:00+00:00",
            "trace_id": "trace-1",
            "payload": payload,
        }
    ).encode("utf-8")


RECEIVED = _envelope(
    "TransactionReceivedV1",
    {
        "transaction_id": str(uuid4()),
        "account_id_hash": "c" * 64,
        "amount": "99.90",
        "currency": "PEN",
        "channel": "POS",
        "device_id": None,
        "occurred_at": "2026-12-24T09:59:00+00:00",
    },
)
SCORED = _envelope(
    "TransactionScoredV1",
    {
        "assessment_id": str(uuid4()),
        "transaction_id": str(uuid4()),
        "account_id_hash": "c" * 64,
        "score": 55,
        "level": "MEDIUM",
        "rules_score": 50,
        "xgb_probability": "0.5",
        "iforest_anomaly": "0.4",
        "degraded_mode": True,
        "model_version": "rules-only",
        "occurred_at": "2026-12-24T09:59:30+00:00",
    },
)
RAISED = _envelope(
    "AlertRaisedV1",
    {
        "alert_id": str(uuid4()),
        "transaction_id": str(uuid4()),
        "account_id_hash": "c" * 64,
        "severity": "HIGH",
        "score": 91,
        "level": "CRITICAL",
        "opened_at": "2026-12-24T10:00:00+00:00",
    },
)


def _consumer(service) -> EventDispatcherConsumer:
    return EventDispatcherConsumer(
        bootstrap_servers="unused:9092", service=service, dead_letters=NoDeadLetters()
    )


@pytest.mark.parametrize(
    ("topic", "raw", "handler", "group"),
    [
        ("transactions.received.v1", RECEIVED, "received", GROUP_RECEIVED),
        ("transactions.scored.v1", SCORED, "scored", GROUP_SCORED),
        ("alerts.raised.v1", RAISED, "raised", GROUP_ALERTS),
    ],
)
async def test_routes_each_topic_to_its_projector(topic, raw, handler, group) -> None:
    service = FakeProjectionService()

    await _consumer(service).process(topic, raw)

    [(name, _, used_group)] = service.calls
    assert (name, used_group) == (handler, group)


async def test_scored_event_derives_the_decision_from_the_score() -> None:
    service = FakeProjectionService()

    await _consumer(service).process("transactions.scored.v1", SCORED)

    [(_, input_, _)] = service.calls
    assert input_.decision == "REVIEW"
    assert input_.degraded_mode is True


async def test_failed_projection_is_retryable() -> None:
    service = FakeProjectionService(
        Failure(ApplicationError.unexpected("project-received", "deadlock"))
    )

    with pytest.raises(MessageFailed):
        await _consumer(service).process("transactions.received.v1", RECEIVED)


async def test_malformed_envelope_raises_value_error() -> None:
    with pytest.raises(ValueError):
        await _consumer(FakeProjectionService()).process("alerts.raised.v1", b'{"message_id": 1}')


async def test_unknown_topic_is_ignored() -> None:
    service = FakeProjectionService()

    await _consumer(service).process("something.else.v1", b"{}")

    assert service.calls == []


def test_subscribes_to_the_four_topics() -> None:
    consumer = _consumer(FakeProjectionService())

    assert set(consumer._topics) == {
        "transactions.received.v1",
        "transactions.scored.v1",
        "alerts.raised.v1",
        "alerts.resolved.v1",
    }
