from __future__ import annotations

import json
import logging
from typing import Any

from shared_contracts.alerts.v1 import AlertRaisedV1, AlertResolvedV1
from shared_contracts.constants import (
    ALERTS_RAISED_V1,
    ALERTS_RESOLVED_V1,
    TRANSACTIONS_RECEIVED_V1,
    TRANSACTIONS_SCORED_V1,
)
from shared_contracts.envelope import Envelope
from shared_contracts.transactions.v1 import TransactionReceivedV1, TransactionScoredV1

from analytics.application.commandservices.projection_application_service import (
    ProjectionApplicationService,
)
from analytics.application.dto.projection_input import (
    AlertRaisedInput,
    AlertResolvedInput,
    TransactionReceivedInput,
    TransactionScoredInput,
)
from analytics.infrastructure.messaging.consumers.kafka_consumer_loop import (
    DeadLetterSink,
    KafkaConsumerLoop,
    RetryPolicy,
    failure_to_exception,
)
from analytics.kernel.application.result import ApplicationError, Failure, Result

logger = logging.getLogger(__name__)


# Consumer-group names match ADR-002 / shared_contracts.constants.
GROUP_RECEIVED = "analytics.ingest-received"
GROUP_SCORED = "analytics.ingest-scored"
GROUP_ALERTS = "analytics.ingest-alerts"


class EventDispatcherConsumer(KafkaConsumerLoop):
    """
    Subscribes to the four analytics topics on one consumer and
    dispatches each envelope to the right projector by topic. One
    consumer per service keeps rebalancing simple; offsets are committed
    after each message by ``KafkaConsumerLoop``, which also retries
    failed projections and dead-letters what still fails.

    The Kafka consumer group is ``group_id``; each topic keeps its own
    idempotency marker group in ``analytics.processed_events``.
    """

    _TOPIC_TO_GROUP: dict[str, str] = {
        TRANSACTIONS_RECEIVED_V1: GROUP_RECEIVED,
        TRANSACTIONS_SCORED_V1: GROUP_SCORED,
        ALERTS_RAISED_V1: GROUP_ALERTS,
        ALERTS_RESOLVED_V1: GROUP_ALERTS,
    }

    def __init__(
        self,
        bootstrap_servers: str,
        service: ProjectionApplicationService,
        dead_letters: DeadLetterSink,
        group_id: str = "analytics.ingest",
        retry: RetryPolicy | None = None,
        **loop_options: Any,
    ) -> None:
        super().__init__(
            bootstrap_servers=bootstrap_servers,
            group_id=group_id,
            topics=tuple(self._TOPIC_TO_GROUP),
            dead_letters=dead_letters,
            retry=retry,
            **loop_options,
        )
        self._service = service

    async def process(self, topic: str, value: bytes | None) -> None:
        await self.dispatch(topic, value)  # type: ignore[arg-type]

    async def dispatch(self, topic: str, raw: bytes | str | dict) -> None:
        """Entry point used by tests: pretend a message on ``topic``
        just arrived, no Kafka required. Raises if the projection failed so
        the loop can retry it or send it to the DLQ."""
        result: Result[None, ApplicationError]
        if topic == TRANSACTIONS_RECEIVED_V1:
            env = _decode(raw, TransactionReceivedV1)
            result = await self._service.on_transaction_received(
                _build_received_input(env), GROUP_RECEIVED
            )
        elif topic == TRANSACTIONS_SCORED_V1:
            env = _decode(raw, TransactionScoredV1)
            result = await self._service.on_transaction_scored(
                _build_scored_input(env), GROUP_SCORED
            )
        elif topic == ALERTS_RAISED_V1:
            env = _decode(raw, AlertRaisedV1)
            result = await self._service.on_alert_raised(
                _build_alert_raised_input(env), GROUP_ALERTS
            )
        elif topic == ALERTS_RESOLVED_V1:
            env = _decode(raw, AlertResolvedV1)
            result = await self._service.on_alert_resolved(
                _build_alert_resolved_input(env), GROUP_ALERTS
            )
        else:
            logger.warning("analytics-consumer-unknown-topic", extra={"topic": topic})
            return
        if isinstance(result, Failure):
            raise failure_to_exception(result.error.code, result.error.detail)


def _decode(raw: bytes | str | dict, payload_cls):
    if isinstance(raw, bytes | bytearray):
        envelope_dict = json.loads(raw.decode("utf-8"))
    elif isinstance(raw, str):
        envelope_dict = json.loads(raw)
    else:
        envelope_dict = dict(raw)
    return Envelope[payload_cls].model_validate(envelope_dict)


def _build_received_input(envelope) -> TransactionReceivedInput:
    payload = envelope.payload
    return TransactionReceivedInput(
        message_id=envelope.message_id,
        transaction_id=payload.transaction_id,
        account_id_hash=payload.account_id_hash,
        amount=payload.amount,
        currency=payload.currency,
        channel=payload.channel,
        country=getattr(payload, "country", None),
        device_id=payload.device_id,
        occurred_at=payload.occurred_at,
        received_at=envelope.occurred_at,
    )


def _build_scored_input(envelope) -> TransactionScoredInput:
    payload = envelope.payload
    return TransactionScoredInput(
        message_id=envelope.message_id,
        transaction_id=payload.transaction_id,
        account_id_hash=payload.account_id_hash,
        risk_score=payload.score,
        level=payload.level,
        decision=_decision_from_score(payload.score),
        model_version=payload.model_version,
        degraded_mode=payload.degraded_mode,
        scored_at=payload.occurred_at,
    )


def _build_alert_raised_input(envelope) -> AlertRaisedInput:
    payload = envelope.payload
    return AlertRaisedInput(
        message_id=envelope.message_id,
        alert_id=payload.alert_id,
        transaction_id=payload.transaction_id,
        account_id_hash=payload.account_id_hash,
        severity=payload.severity,
        score=payload.score,
        level=payload.level,
        opened_at=payload.opened_at,
    )


def _build_alert_resolved_input(envelope) -> AlertResolvedInput:
    payload = envelope.payload
    return AlertResolvedInput(
        message_id=envelope.message_id,
        alert_id=payload.alert_id,
        transaction_id=payload.transaction_id,
        previous_status=payload.previous_status,
        new_status=payload.new_status,
        analyst_id=payload.analyst_id,
        reason=payload.reason,
        closed_at=payload.closed_at,
    )


def _decision_from_score(score: int) -> str:
    """Mirror of ``scoring-service`` Decision thresholds (ADR-007):
    APPROVE < 40, REVIEW 40..89, BLOCK >= 90. Duplicated here on purpose
    so analytics-service does not depend on scoring."""
    if score < 40:
        return "APPROVE"
    if score < 90:
        return "REVIEW"
    return "BLOCK"
