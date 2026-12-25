from __future__ import annotations

from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from fastapi import FastAPI

from transaction.kernel.tracing import bind_trace_id, new_trace_id, reset_trace_id

HEADER = b"x-trace-id"
_MAX_LENGTH = 128

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]


class TraceIdMiddleware:
    """
    Gives every HTTP request a trace id: the incoming ``X-Trace-Id`` or a
    new UUID. The id is added to the request headers (so handlers that read
    ``request.headers`` see it), bound to the trace context for logs and
    outbox envelopes, and echoed in the response.
    """

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = [(k, v) for k, v in scope.get("headers", []) if k != HEADER]
        incoming = next((v for k, v in scope.get("headers", []) if k == HEADER), b"")
        trace_id = incoming.decode("latin-1").strip()
        if not trace_id or len(trace_id) > _MAX_LENGTH:
            trace_id = new_trace_id()
        headers.append((HEADER, trace_id.encode("latin-1")))
        scope = {**scope, "headers": headers}

        async def send_with_trace(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != HEADER
                ]
                response_headers.append((HEADER, trace_id.encode("latin-1")))
                message = {**message, "headers": response_headers}
            await send(message)

        token = bind_trace_id(trace_id)
        try:
            await self.app(scope, receive, send_with_trace)
        finally:
            reset_trace_id(token)


def register(app: FastAPI) -> None:
    """Register last so it wraps every other middleware."""
    app.add_middleware(TraceIdMiddleware)
