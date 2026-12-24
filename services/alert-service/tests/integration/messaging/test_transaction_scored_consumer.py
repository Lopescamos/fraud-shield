from __future__ import annotations

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from alert.infrastructure.messaging.consumers.kafka_consumer_loop import (
    MessageFailed,
    MessageRejected,
)
from alert.infrastructure.messaging.consumers.transaction_scored_consumer import (
    TransactionScoredConsumer,
)
from alert.infrastructure.persistence.entities.processed_event_persistence_entity import (
    ProcessedEventPersistenceEntity,
)
from alert.kernel.application.result import ApplicationError, Failure, Success

pytestmark = pytest.mark.integration

GROUP = "alert.raise-on-scored"


class FakeAlertService:
    def __init__(self, result=None) -> None:
        self.commands: list = []
        self._result = result or Success(uuid4())

    async def raise_from_score(self, command):
        self.commands.append(command)
        return self._result


class NoDeadLetters:
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish(self, topic, key, value, headers) -> None:
        raise AssertionError("handle_payload never dead-letters")


def _envelope(message_id: UUID, transaction_id: UUID, score: int = 95) -> bytes:
    return json.dumps(
        {
            "message_id": str(message_id),
            "message_type": "TransactionScoredV1",
            "schema_version": 1,
            "occurred_at": "2026-12-24T10:00:00+00:00",
            "trace_id": "trace-1",
            "payload": {
                "assessment_id": str(uuid4()),
                "transaction_id": str(transaction_id),
                "account_id_hash": "b" * 64,
                "score": score,
                "level": "CRITICAL",
                "rules_score": 90,
                "xgb_probability": "0.9",
                "iforest_anomaly": "0.8",
                "degraded_mode": False,
                "model_version": "xgb-1",
                "occurred_at": "2026-12-24T09:59:30+00:00",
            },
        }
    ).encode("utf-8")


def _consumer(session_factory, service) -> TransactionScoredConsumer:
    return TransactionScoredConsumer(
        bootstrap_servers="unused:9092",
        group_id=GROUP,
        session_factory=session_factory,
        service=service,
        dead_letters=NoDeadLetters(),
    )


async def _marker_exists(session_factory, message_id: UUID) -> bool:
    async with session_factory() as session:
        row = await session.scalar(
            select(ProcessedEventPersistenceEntity).where(
                ProcessedEventPersistenceEntity.message_id == message_id,
                ProcessedEventPersistenceEntity.consumer_group == GROUP,
            )
        )
        return row is not None


async def test_raises_alert_once_even_if_the_message_is_redelivered(
    session_factory,
) -> None:
    service = FakeAlertService()
    consumer = _consumer(session_factory, service)
    message_id, transaction_id = uuid4(), uuid4()

    await consumer.process("transactions.scored.v1", _envelope(message_id, transaction_id))
    await consumer.process("transactions.scored.v1", _envelope(message_id, transaction_id))

    [command] = service.commands
    assert command.transaction_id == transaction_id
    assert command.decision == "BLOCK"
    assert await _marker_exists(session_factory, message_id)


async def test_unexpected_failure_is_retryable_and_leaves_no_marker(
    session_factory,
) -> None:
    service = FakeAlertService(Failure(ApplicationError.unexpected("raise", "db down")))
    consumer = _consumer(session_factory, service)
    message_id = uuid4()

    with pytest.raises(MessageFailed):
        await consumer.process("transactions.scored.v1", _envelope(message_id, uuid4()))

    assert not await _marker_exists(session_factory, message_id)


async def test_conflict_is_rejected(session_factory) -> None:
    service = FakeAlertService(Failure(ApplicationError.conflict("alert", "duplicate")))
    consumer = _consumer(session_factory, service)

    with pytest.raises(MessageRejected):
        await consumer.process("transactions.scored.v1", _envelope(uuid4(), uuid4()))


async def test_malformed_envelope_raises_value_error(session_factory) -> None:
    consumer = _consumer(session_factory, FakeAlertService())

    with pytest.raises(ValueError):
        await consumer.process("transactions.scored.v1", b'{"payload": {"score": 500}}')
