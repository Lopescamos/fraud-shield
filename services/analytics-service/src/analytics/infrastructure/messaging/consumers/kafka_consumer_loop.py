from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from analytics.infrastructure.messaging.consumers.consumer_metrics import (
    LAG,
    MESSAGES,
    PROCESSING_SECONDS,
)
from analytics.kernel.tracing import bind_trace_id, new_trace_id, reset_trace_id

logger = logging.getLogger(__name__)

DLQ_SUFFIX = ".dlq"

# A malformed message fails the same way on every try, so it goes straight
# to the DLQ. ValueError covers json.JSONDecodeError, UnicodeDecodeError and
# pydantic.ValidationError.
NON_RETRYABLE: tuple[type[Exception], ...] = (ValueError, TypeError, KeyError)


class MessageRejected(ValueError):
    """The application refused the message; retrying will not change that."""


class MessageFailed(RuntimeError):
    """The application failed on this message; worth trying again."""


def failure_to_exception(code: str, detail: str) -> Exception:
    """Turn an application ``Failure`` into the exception the loop expects:
    only ``unexpected`` errors are retried, the rest go to the DLQ."""
    if code == "unexpected":
        return MessageFailed(f"{code}: {detail}")
    return MessageRejected(f"{code}: {detail}")


class DeadLetterSink(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish(
        self,
        topic: str,
        key: bytes | None,
        value: bytes | None,
        headers: list[tuple[str, bytes]],
    ) -> None: ...


class RetryPolicy:
    """How many times a message is tried and how long to wait in between."""

    def __init__(
        self,
        max_attempts: int = 3,
        base_delay_s: float = 0.5,
        max_delay_s: float = 10.0,
    ) -> None:
        self.max_attempts = max_attempts
        self.base_delay_s = base_delay_s
        self.max_delay_s = max_delay_s

    def delay(self, attempt: int) -> float:
        return float(min(self.base_delay_s * (2 ** (attempt - 1)), self.max_delay_s))


class KafkaConsumerLoop:
    """
    Base Kafka consumer: subclasses only implement ``process``.

    - Connects in the background and keeps reconnecting, so the service
      starts even when Kafka is not up yet.
    - Tries each message up to ``RetryPolicy.max_attempts`` times with
      exponential backoff; malformed messages are not retried.
    - A message that still fails goes to ``<topic>.dlq`` with the error in
      its headers. The offset is committed only after the message was
      processed or dead-lettered.
    - If the DLQ publish fails too, the consumer seeks back to the message
      so it is read again instead of being skipped.
    """

    def __init__(
        self,
        *,
        bootstrap_servers: str,
        group_id: str,
        topics: tuple[str, ...],
        dead_letters: DeadLetterSink,
        retry: RetryPolicy | None = None,
        reconnect_max_s: float = 30.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        consumer_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._bootstrap_servers = bootstrap_servers
        self._group_id = group_id
        self._topics = topics
        self._dead_letters = dead_letters
        self._retry = retry or RetryPolicy()
        self._reconnect_max_s = reconnect_max_s
        self._sleep = sleep
        self._consumer_factory = consumer_factory or self._default_consumer
        self._consumer: Any | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    @property
    def is_connected(self) -> bool:
        return self._consumer is not None

    async def process(self, topic: str, value: bytes | None) -> None:
        raise NotImplementedError

    async def start(self) -> None:
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())
        logger.info(
            "kafka-consumer-started",
            extra={"topics": list(self._topics), "group_id": self._group_id},
        )

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self._disconnect()
        logger.info("kafka-consumer-stopped", extra={"group_id": self._group_id})

    def _default_consumer(self) -> Any:
        from aiokafka import AIOKafkaConsumer

        return AIOKafkaConsumer(
            *self._topics,
            bootstrap_servers=self._bootstrap_servers,
            group_id=self._group_id,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
        )

    async def _connect(self) -> None:
        consumer = self._consumer_factory()
        try:
            await consumer.start()
            await self._dead_letters.start()
        except Exception:
            with contextlib.suppress(Exception):
                await consumer.stop()
            raise
        self._consumer = consumer
        logger.info("kafka-consumer-connected", extra={"group_id": self._group_id})

    async def _disconnect(self) -> None:
        consumer, self._consumer = self._consumer, None
        if consumer is not None:
            with contextlib.suppress(Exception):
                await consumer.stop()
        with contextlib.suppress(Exception):
            await self._dead_letters.stop()

    async def _run(self) -> None:
        failures = 0
        while not self._stop_event.is_set():
            try:
                if self._consumer is None:
                    await self._connect()
                    failures = 0
                assert self._consumer is not None
                msg = await self._consumer.getone()
            except asyncio.CancelledError:
                raise
            except Exception:
                failures += 1
                logger.exception("kafka-consumer-poll-failed", extra={"group_id": self._group_id})
                await self._disconnect()
                await self._sleep(min(0.5 * (2**failures), self._reconnect_max_s))
                continue
            await self._handle_message(msg)

    async def _handle_message(self, msg: Any) -> None:
        assert self._consumer is not None
        try:
            await self.process_with_retry(msg.topic, msg.key, msg.value)
            await self._consumer.commit()
            self._record_lag(msg)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "kafka-consumer-message-not-settled",
                extra={"topic": msg.topic, "offset": msg.offset},
            )
            from aiokafka import TopicPartition

            self._consumer.seek(TopicPartition(msg.topic, msg.partition), msg.offset)
            await self._sleep(self._retry.max_delay_s)

    def _record_lag(self, msg: Any) -> None:
        highwater = getattr(self._consumer, "highwater", None)
        if highwater is None:
            return
        from aiokafka import TopicPartition

        end = highwater(TopicPartition(msg.topic, msg.partition))
        if end is not None:
            LAG.labels(self._group_id, msg.topic, str(msg.partition)).set(
                max(end - msg.offset - 1, 0)
            )

    async def process_with_retry(self, topic: str, key: bytes | None, value: bytes | None) -> None:
        token = bind_trace_id(_trace_id_of(value))
        started = time.perf_counter()
        try:
            await self._process_with_retry(topic, key, value)
        finally:
            PROCESSING_SECONDS.labels(self._group_id, topic).observe(time.perf_counter() - started)
            reset_trace_id(token)

    async def _process_with_retry(self, topic: str, key: bytes | None, value: bytes | None) -> None:
        attempt = 0
        while True:
            attempt += 1
            try:
                await self.process(topic, value)
                MESSAGES.labels(self._group_id, topic, "processed").inc()
                return
            except asyncio.CancelledError:
                raise
            except NON_RETRYABLE as exc:
                error: Exception = exc
                break
            except Exception as exc:
                error = exc
                if attempt >= self._retry.max_attempts:
                    break
                MESSAGES.labels(self._group_id, topic, "retried").inc()
                logger.warning(
                    "kafka-message-retry",
                    extra={"topic": topic, "attempt": attempt},
                    exc_info=True,
                )
                await self._sleep(self._retry.delay(attempt))

        await self._dead_letters.publish(
            topic + DLQ_SUFFIX,
            key,
            value,
            [
                ("x-original-topic", topic.encode("utf-8")),
                ("x-consumer-group", self._group_id.encode("utf-8")),
                ("x-attempts", str(attempt).encode("utf-8")),
                ("x-error", f"{type(error).__name__}: {error}"[:500].encode("utf-8")),
            ],
        )
        MESSAGES.labels(self._group_id, topic, "dead_lettered").inc()
        logger.error(
            "kafka-message-dead-lettered",
            extra={
                "topic": topic,
                "attempts": attempt,
                "error": type(error).__name__,
            },
        )


def _trace_id_of(value: bytes | None) -> str:
    """The envelope's ``trace_id``, or a new one if the message has none."""
    try:
        trace_id = json.loads(value or b"").get("trace_id")
    except (ValueError, AttributeError):
        trace_id = None
    return trace_id if isinstance(trace_id, str) and trace_id else new_trace_id()
