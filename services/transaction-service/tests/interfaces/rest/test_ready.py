from __future__ import annotations

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from transaction.interfaces.rest.health_controller import router


class _Conn:
    async def __aenter__(self) -> _Conn:
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def execute(self, statement) -> None:
        return None


class FakeEngine:
    def __init__(self, reachable: bool = True) -> None:
        self._reachable = reachable

    def connect(self) -> _Conn:
        if not self._reachable:
            raise ConnectionError("database unreachable")
        return _Conn()


class FakeComponent:
    def __init__(self, connected: bool) -> None:
        self.is_connected = connected


async def _ready(engine=None, components=None):
    app = FastAPI()
    app.include_router(router)
    app.state.engine = engine
    if components is not None:
        app.state.messaging_components = components
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        return await client.get("/ready")


async def test_ready_when_database_is_up_and_messaging_is_off() -> None:
    response = await _ready(FakeEngine(), [])

    assert response.status_code == 200
    assert response.json() == {"status": "UP", "checks": {"database": "UP"}}


async def test_ready_when_database_and_kafka_are_up() -> None:
    response = await _ready(FakeEngine(), [FakeComponent(True), FakeComponent(True)])

    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "UP", "kafka": "UP"}


async def test_not_ready_when_a_messaging_component_lost_kafka() -> None:
    response = await _ready(FakeEngine(), [FakeComponent(True), FakeComponent(False)])

    assert response.status_code == 503
    assert response.json() == {"status": "DOWN", "checks": {"database": "UP", "kafka": "DOWN"}}


async def test_not_ready_when_database_is_unreachable() -> None:
    response = await _ready(FakeEngine(reachable=False), [])

    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "DOWN"


async def test_health_stays_up_regardless_of_dependencies() -> None:
    app = FastAPI()
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.get("/health")

    assert response.json() == {"status": "UP"}
