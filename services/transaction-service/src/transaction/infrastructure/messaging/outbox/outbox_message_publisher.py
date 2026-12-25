from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from transaction.application.internal.outboundservices.messaging.message_publisher import (
    MessagePublisher,
)
from transaction.infrastructure.messaging.outbox.outbox_persistence_entity import (
    OutboxPersistenceEntity,
)
from transaction.kernel.tracing import current_trace_id, new_trace_id


def _default_trace_id() -> str:
    """The trace of the request or message being handled, so the event
    can be followed across services (US-26)."""
    return current_trace_id() or new_trace_id()


class OutboxMessagePublisher(MessagePublisher):
    """
    Writes the integration message into ``tx.outbox_events`` using the
    current session. The relay job (disabled until Kafka is up) is the
    only piece that actually talks to the broker.
    """

    def __init__(
        self,
        session: AsyncSession,
        trace_id_provider: Callable[[], str] | None = None,
    ) -> None:
        self._session = session
        self._trace_id = trace_id_provider or _default_trace_id

    async def publish(
        self,
        channel: str,
        key: str,
        message_type: str,
        schema_version: int,
        payload: Any,
    ) -> None:
        message_id = uuid4()
        payload_dict = (
            payload.model_dump(mode="json")
            if hasattr(payload, "model_dump")
            else payload
        )
        envelope = {
            "message_id": str(message_id),
            "message_type": message_type,
            "schema_version": schema_version,
            "occurred_at": datetime.now(UTC).isoformat(),
            "trace_id": self._trace_id(),
            "payload": payload_dict,
        }
        self._session.add(
            OutboxPersistenceEntity(
                message_id=message_id,
                channel=channel,
                message_key=key,
                message_type=message_type,
                schema_version=schema_version,
                payload=envelope,
            )
        )
