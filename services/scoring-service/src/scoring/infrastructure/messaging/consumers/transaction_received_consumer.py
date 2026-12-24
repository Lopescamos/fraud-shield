from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from shared_contracts.constants import TRANSACTIONS_RECEIVED_V1
from shared_contracts.envelope import Envelope
from shared_contracts.transactions.v1 import TransactionReceivedV1
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from scoring.application.commandservices.scoring_application_service import (
    ScoringApplicationService,
)
from scoring.domain.model.commands.score_transaction_command import (
    ScoreTransactionCommand,
)
from scoring.infrastructure.messaging.consumers.kafka_consumer_loop import (
    DeadLetterSink,
    KafkaConsumerLoop,
    RetryPolicy,
    failure_to_exception,
)
from scoring.infrastructure.persistence.repositories.processed_event_store_impl import (
    ProcessedEventStoreImpl,
)
from scoring.kernel.application.result import Failure
from scoring.kernel.messaging.idempotent_executor import IdempotentExecutor


class TransactionReceivedConsumer(KafkaConsumerLoop):
    """
    Kafka consumer for ``transactions.received.v1``. Translates each
    envelope into a ``ScoreTransactionCommand`` and runs it through the
    ``ScoringApplicationService``. Idempotency is backed by
    ``scoring.processed_events``; retries and the DLQ come from
    ``KafkaConsumerLoop``.
    """

    def __init__(
        self,
        bootstrap_servers: str,
        group_id: str,
        session_factory: async_sessionmaker[AsyncSession],
        service_factory: Callable[[], ScoringApplicationService],
        dead_letters: DeadLetterSink,
        topic: str = TRANSACTIONS_RECEIVED_V1,
        retry: RetryPolicy | None = None,
        **loop_options: Any,
    ) -> None:
        super().__init__(
            bootstrap_servers=bootstrap_servers,
            group_id=group_id,
            topics=(topic,),
            dead_letters=dead_letters,
            retry=retry,
            **loop_options,
        )
        self._session_factory = session_factory
        self._service_factory = service_factory

    async def process(self, topic: str, value: bytes | None) -> None:
        await self.handle_payload(value)  # type: ignore[arg-type]

    async def handle_payload(self, raw: bytes | str | dict) -> None:
        """Entry point exposed for tests: pretend a message just arrived."""
        if isinstance(raw, bytes | bytearray):
            envelope_dict = json.loads(raw.decode("utf-8"))
        elif isinstance(raw, str):
            envelope_dict = json.loads(raw)
        else:
            envelope_dict = dict(raw)

        envelope = Envelope[TransactionReceivedV1].model_validate(envelope_dict)

        async with self._session_factory() as session:
            async with session.begin():
                executor = IdempotentExecutor(ProcessedEventStoreImpl(session))

                async def _execute() -> None:
                    command = ScoreTransactionCommand(
                        transaction_id=envelope.payload.transaction_id,
                        account_id_hash=envelope.payload.account_id_hash,
                        amount=envelope.payload.amount,
                        currency=envelope.payload.currency,
                        channel=envelope.payload.channel,
                        occurred_at=envelope.payload.occurred_at,
                        device_id=envelope.payload.device_id,
                    )
                    service = self._service_factory()
                    result = await service.handle(command)
                    if isinstance(result, Failure):
                        raise failure_to_exception(result.error.code, result.error.detail)

                await executor.run_once(
                    message_id=envelope.message_id,
                    group=self._group_id,
                    operation=_execute,
                )
