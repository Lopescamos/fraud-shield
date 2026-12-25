from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from scoring.infrastructure.messaging.outbox.outbox_persistence_entity import (
    OutboxPersistenceEntity,
)

logger = logging.getLogger(__name__)


class BrokerPublisher(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish(self, channel: str, key: str, envelope: dict) -> None: ...


class OutboxRelay:
    """
    Polls ``scoring.outbox_events`` for PENDING rows and publishes them to
    Kafka in creation order.

    - A row is marked PUBLISHED on success.
    - On a publish error the row's ``attempts`` grows, the batch stops (so
      later rows never overtake it) and the relay backs off exponentially.
      After ``max_attempts`` the row is marked FAILED and the relay moves on.
    - If Kafka is down at startup the service still starts: the relay keeps
      retrying the broker connection in the background.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        broker: BrokerPublisher,
        interval_ms: int = 500,
        batch_size: int = 50,
        max_attempts: int = 10,
        max_backoff_s: float = 30.0,
    ) -> None:
        self._session_factory = session_factory
        self._broker = broker
        self._interval = interval_ms / 1000.0
        self._batch_size = batch_size
        self._max_attempts = max_attempts
        self._max_backoff = max_backoff_s
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def start(self) -> None:
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())
        logger.info("outbox-relay-started")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            await self._task
            self._task = None
        if self._connected:
            await self._broker.stop()
            self._connected = False
        logger.info("outbox-relay-stopped")

    async def _run(self) -> None:
        failures = 0
        while not self._stop_event.is_set():
            ok = False
            try:
                if not self._connected:
                    await self._broker.start()
                    self._connected = True
                    logger.info("outbox-relay-broker-connected")
                ok = await self.drain_once()
            except Exception:
                logger.exception("outbox-relay-iteration-failed")
            failures = 0 if ok else failures + 1
            delay = self._interval if ok else self._backoff(failures)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
            except TimeoutError:
                continue

    def _backoff(self, failures: int) -> float:
        return float(min(self._interval * (2**failures), self._max_backoff))

    async def drain_once(self) -> bool:
        """Publish one batch. Returns False if a publish failed."""
        async with self._session_factory() as session:
            async with session.begin():
                rows = (
                    (
                        await session.execute(
                            select(OutboxPersistenceEntity)
                            .where(OutboxPersistenceEntity.status == "PENDING")
                            .order_by(OutboxPersistenceEntity.id)
                            .limit(self._batch_size)
                            .with_for_update(skip_locked=True)
                        )
                    )
                    .scalars()
                    .all()
                )

                for row in rows:
                    try:
                        await self._broker.publish(
                            channel=row.channel,
                            key=row.message_key,
                            envelope=row.payload,
                        )
                    except Exception:
                        row.attempts += 1
                        if row.attempts >= self._max_attempts:
                            row.status = "FAILED"
                            logger.exception(
                                "outbox-relay-message-failed",
                                extra={"message_id": str(row.message_id)},
                            )
                        else:
                            logger.exception(
                                "outbox-relay-publish-failed",
                                extra={
                                    "message_id": str(row.message_id),
                                    "attempts": row.attempts,
                                },
                            )
                        return False
                    row.status = "PUBLISHED"
                    row.published_at = datetime.now(UTC)
        return True
