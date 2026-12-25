from __future__ import annotations

import json
import logging

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from transaction.infrastructure.logging import JsonFormatter
from transaction.interfaces.rest.trace_middleware import TraceIdMiddleware
from transaction.kernel.tracing import bind_trace_id, current_trace_id, reset_trace_id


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


class _RecordingSession:
    def __init__(self) -> None:
        self.added: list = []

    def add(self, entity) -> None:
        self.added.append(entity)


async def test_outbox_envelope_carries_the_current_trace_id() -> None:
    from transaction.infrastructure.messaging.outbox.outbox_message_publisher import (
        OutboxMessagePublisher,
    )

    session = _RecordingSession()
    token = bind_trace_id("trace-outbox-1")
    try:
        await OutboxMessagePublisher(session).publish(  # type: ignore[arg-type]
            channel="c.v1", key="k", message_type="T", schema_version=1, payload={"a": 1}
        )
    finally:
        reset_trace_id(token)

    assert session.added[0].payload["trace_id"] == "trace-outbox-1"
