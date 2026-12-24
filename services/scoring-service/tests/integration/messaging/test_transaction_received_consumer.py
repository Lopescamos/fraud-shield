from __future__ import annotations

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from scoring.infrastructure.messaging.consumers.kafka_consumer_loop import (
    MessageFailed,
    MessageRejected,
)
from scoring.infrastructure.messaging.consumers.transaction_received_consumer import (
    TransactionReceivedConsumer,
)
from scoring.infrastructure.persistence.entities.processed_event_persistence_entity import (
    ProcessedEventPersistenceEntity,
)
from scoring.kernel.application.result import ApplicationError, Failure, Success

pytestmark = pytest.mark.integration

GROUP = "scoring.assess-transaction"


class FakeScoringService:
    def __init__(self, result=None) -> None:
        self.commands: list = []
        self._result = result or Success(uuid4())

    async def handle(self, command, idempotency_key=None):
        self.commands.append(command)
        return self._result


class NoDeadLetters:
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish(self, topic, key, value, headers) -> None:
        raise AssertionError("handle_payload never dead-letters")


def _envelope(message_id: UUID, transaction_id: UUID) -> bytes:
    return json.dumps(
        {
            "message_id": str(message_id),
            "message_type": "TransactionReceivedV1",
            "schema_version": 1,
            "occurred_at": "2026-12-24T10:00:00+00:00",
            "trace_id": "trace-1",
            "payload": {
                "transaction_id": str(transaction_id),
                "account_id_hash": "a" * 64,
                "amount": "1500.00",
                "currency": "PEN",
                "channel": "WEB",
                "device_id": "dev-1",
                "occurred_at": "2026-12-24T09:59:00+00:00",
            },
        }
    ).encode("utf-8")


def _consumer(session_factory, service) -> TransactionReceivedConsumer:
    return TransactionReceivedConsumer(
        bootstrap_servers="unused:9092",
        group_id=GROUP,
        session_factory=session_factory,
        service_factory=lambda: service,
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


async def test_scores_once_even_if_the_message_is_redelivered(session_factory) -> None:
    service = FakeScoringService()
    consumer = _consumer(session_factory, service)
    message_id, transaction_id = uuid4(), uuid4()

    await consumer.process("transactions.received.v1", _envelope(message_id, transaction_id))
    await consumer.process("transactions.received.v1", _envelope(message_id, transaction_id))

    assert len(service.commands) == 1
    assert service.commands[0].transaction_id == transaction_id
    assert await _marker_exists(session_factory, message_id)


async def test_unexpected_failure_is_retryable_and_leaves_no_marker(
    session_factory,
) -> None:
    service = FakeScoringService(
        Failure(ApplicationError.unexpected("evaluate-rules", "yaml missing"))
    )
    consumer = _consumer(session_factory, service)
    message_id = uuid4()

    with pytest.raises(MessageFailed):
        await consumer.process("transactions.received.v1", _envelope(message_id, uuid4()))

    assert not await _marker_exists(session_factory, message_id)


async def test_validation_failure_is_rejected(session_factory) -> None:
    service = FakeScoringService(
        Failure(ApplicationError.validation_error("score", "out of range"))
    )
    consumer = _consumer(session_factory, service)

    with pytest.raises(MessageRejected):
        await consumer.process("transactions.received.v1", _envelope(uuid4(), uuid4()))


async def test_malformed_envelope_raises_value_error(session_factory) -> None:
    consumer = _consumer(session_factory, FakeScoringService())

    with pytest.raises(ValueError):
        await consumer.process("transactions.received.v1", b'{"message_id": "nope"}')
