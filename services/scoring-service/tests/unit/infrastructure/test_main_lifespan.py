from __future__ import annotations

import pytest

import scoring.main as main_module
from scoring.infrastructure.config.settings import Settings


class FakeComponent:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.events: list[str] = []

    async def start(self) -> None:
        self.events.append("start")

    async def stop(self) -> None:
        self.events.append("stop")


class FakeRelay(FakeComponent):
    instances: list[FakeRelay] = []

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        FakeRelay.instances.append(self)


class FakeConsumer(FakeComponent):
    instances: list[FakeConsumer] = []

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        FakeConsumer.instances.append(self)


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeRelay.instances.clear()
    FakeConsumer.instances.clear()
    monkeypatch.setattr(main_module, "OutboxRelay", FakeRelay)
    monkeypatch.setattr(main_module, "TransactionReceivedConsumer", FakeConsumer)


def _settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://u:p@localhost:5432/db",
        kafka_bootstrap_servers="broker:9092",
        **overrides,
    )


async def test_relay_and_consumer_run_during_lifespan_when_enabled() -> None:
    app = main_module.create_app(_settings(outbox_relay_enabled=True, consumer_enabled=True))
    [relay], [consumer] = FakeRelay.instances, FakeConsumer.instances

    async with app.router.lifespan_context(app):
        assert relay.events == ["start"]
        assert consumer.events == ["start"]

    assert relay.events == ["start", "stop"]
    assert consumer.events == ["start", "stop"]
    assert consumer.kwargs["group_id"] == "scoring.assess-transaction"
    assert consumer.kwargs["topic"] == "transactions.received.v1"
    assert consumer.kwargs["service_factory"]() is app.state.scoring_application_service


async def test_nothing_starts_when_switches_are_off() -> None:
    app = main_module.create_app(_settings())

    async with app.router.lifespan_context(app):
        pass

    assert FakeRelay.instances == []
    assert FakeConsumer.instances == []
    assert app.state.outbox_relay is None
    assert app.state.transaction_received_consumer is None
