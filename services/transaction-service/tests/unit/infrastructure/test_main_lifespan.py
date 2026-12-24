from __future__ import annotations

import pytest

import transaction.main as main_module
from transaction.infrastructure.config.settings import Settings


class FakeRelay:
    instances: list[FakeRelay] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.started = False
        self.stopped = False
        FakeRelay.instances.append(self)

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True


@pytest.fixture(autouse=True)
def fake_relay(monkeypatch):
    FakeRelay.instances.clear()
    monkeypatch.setattr(main_module, "OutboxRelay", FakeRelay)


def _settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://u:p@localhost:5432/db",
        kafka_bootstrap_servers="broker:9092",
        **overrides,
    )


async def test_relay_runs_during_lifespan_when_enabled() -> None:
    app = main_module.create_app(_settings(outbox_relay_enabled=True))
    relay = FakeRelay.instances[0]

    async with app.router.lifespan_context(app):
        assert relay.started is True
        assert relay.stopped is False

    assert relay.stopped is True
    assert app.state.outbox_relay is relay


async def test_no_relay_when_disabled() -> None:
    app = main_module.create_app(_settings(outbox_relay_enabled=False))

    async with app.router.lifespan_context(app):
        pass

    assert FakeRelay.instances == []
    assert app.state.outbox_relay is None
