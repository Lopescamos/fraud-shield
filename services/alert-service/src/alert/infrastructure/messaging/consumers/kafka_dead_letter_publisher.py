from __future__ import annotations

from typing import Any


class KafkaDeadLetterPublisher:
    """
    Copies a message that could not be processed to its ``<topic>.dlq``
    as-is (same key and bytes) plus headers that explain why.
    """

    def __init__(self, bootstrap_servers: str) -> None:
        self._bootstrap_servers = bootstrap_servers
        self._producer: Any | None = None

    async def start(self) -> None:
        if self._producer is not None:
            return
        from aiokafka import AIOKafkaProducer

        producer = AIOKafkaProducer(bootstrap_servers=self._bootstrap_servers)
        try:
            await producer.start()
        except Exception:
            await producer.stop()
            raise
        self._producer = producer

    async def stop(self) -> None:
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def publish(
        self,
        topic: str,
        key: bytes | None,
        value: bytes | None,
        headers: list[tuple[str, bytes]],
    ) -> None:
        if self._producer is None:
            raise RuntimeError("[KafkaDeadLetterPublisher] start() was not called")
        await self._producer.send_and_wait(topic, value=value, key=key, headers=headers)
