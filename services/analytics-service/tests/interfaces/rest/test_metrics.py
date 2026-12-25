from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from analytics.infrastructure.config.settings import Settings
from analytics.main import create_app


def _app():
    return create_app(
        Settings(_env_file=None, database_url="postgresql+asyncpg://u:p@localhost:5432/db")
    )


async def test_metrics_endpoint_reports_requests_per_route() -> None:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as client:
        await client.get("/openapi.json")
        response = await client.get("/metrics")

    assert response.status_code == 200
    assert "http_requests_total" in response.text
    assert 'handler="/openapi.json"' in response.text


async def test_probes_are_not_counted() -> None:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as client:
        await client.get("/health")
        response = await client.get("/metrics")

    assert 'handler="/health"' not in response.text


async def test_metrics_are_not_part_of_the_public_api_schema() -> None:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as client:
        schema = (await client.get("/openapi.json")).json()

    assert "/metrics" not in schema["paths"]


async def test_metrics_do_not_need_the_api_key() -> None:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as client:
        assert (await client.get("/metrics")).status_code == 200
        assert (await client.get("/analytics/metrics/summary")).status_code == 401


async def test_metrics_include_the_kafka_consumer_metrics() -> None:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as client:
        response = await client.get("/metrics")

    for name in (
        "kafka_consumer_messages",
        "kafka_consumer_processing_seconds",
        "kafka_consumer_lag",
    ):
        assert f"# TYPE {name}" in response.text
