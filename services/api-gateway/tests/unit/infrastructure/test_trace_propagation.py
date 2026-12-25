from __future__ import annotations

import json
import logging

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from gateway.infrastructure.logging import JsonFormatter
from gateway.interfaces.rest.trace_middleware import TraceIdMiddleware
from gateway.kernel.tracing import bind_trace_id, current_trace_id, reset_trace_id


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/echo")
    async def echo(request: Request) -> dict:
        return {"context": current_trace_id(), "header": request.headers.get("x-trace-id")}

    app.add_middleware(TraceIdMiddleware)
    return app


async def _get(headers: dict[str, str] | None = None):
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as client:
        return await client.get("/echo", headers=headers or {})


async def test_generates_a_trace_id_when_the_request_has_none() -> None:
    response = await _get()

    body = response.json()
    assert body["context"]
    assert body["context"] == body["header"] == response.headers["x-trace-id"]


async def test_keeps_the_incoming_trace_id() -> None:
    response = await _get({"X-Trace-Id": "trace-from-gateway"})

    assert response.json() == {"context": "trace-from-gateway", "header": "trace-from-gateway"}
    assert response.headers["x-trace-id"] == "trace-from-gateway"


async def test_replaces_an_oversized_trace_id() -> None:
    response = await _get({"X-Trace-Id": "x" * 500})

    assert len(response.headers["x-trace-id"]) == 36


async def test_trace_context_is_cleared_after_the_request() -> None:
    await _get({"X-Trace-Id": "trace-1"})

    assert current_trace_id() is None


def test_json_logs_carry_the_current_trace_id() -> None:
    token = bind_trace_id("trace-log-1")
    try:
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello", None, None)
        payload = json.loads(JsonFormatter().format(record))
    finally:
        reset_trace_id(token)

    assert payload["trace_id"] == "trace-log-1"


async def test_gateway_forwards_a_trace_id_downstream() -> None:
    from fastapi import Response

    from gateway.infrastructure.config.settings import Settings
    from gateway.main import create_app

    class StubProxy:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def forward(self, **kwargs):
            self.calls.append(kwargs)
            return Response(content=b"{}", status_code=202, media_type="application/json")

    app = create_app(Settings(_env_file=None, users="", posting_api_key="posting-key"))
    proxy = StubProxy()
    app.state.proxy_client = proxy
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.post(
            "/api/v1/transactions", json={"amount": "1"}, headers={"X-API-Key": "posting-key"}
        )

    sent = proxy.calls[0]["headers"]["X-Trace-Id"]
    assert sent == response.headers["x-trace-id"]
    assert len(sent) == 36
