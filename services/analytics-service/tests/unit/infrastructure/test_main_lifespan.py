from __future__ import annotations

import pytest

import analytics.main as main_module
from analytics.infrastructure.config.settings import Settings


class FakeConsumer:
    instances: list[FakeConsumer] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.events: list[str] = []
        FakeConsumer.instances.append(self)

    async def start(self) -> None:
        self.events.append("start")

    async def stop(self) -> None:
        self.events.append("stop")


@pytest.fixture(autouse=True)
def fake_consumer(monkeypatch):
    FakeConsumer.instances.clear()
    monkeypatch.setattr(main_module, "EventDispatcherConsumer", FakeConsumer)


def _settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://u:p@localhost:5432/db",
        kafka_bootstrap_servers="broker:9092",
        **overrides,
    )


async def test_consumer_runs_during_lifespan_when_enabled() -> None:
    app = main_module.create_app(_settings(consumer_enabled=True))
    [consumer] = FakeConsumer.instances

    async with app.router.lifespan_context(app):
        assert consumer.events == ["start"]

    assert consumer.events == ["start", "stop"]
    assert consumer.kwargs["group_id"] == "analytics.ingest"
    assert consumer.kwargs["service"] is app.state.projection_application_service


async def test_no_consumer_when_disabled() -> None:
    app = main_module.create_app(_settings())

    async with app.router.lifespan_context(app):
        pass

    assert FakeConsumer.instances == []
    assert app.state.event_dispatcher_consumer is None
