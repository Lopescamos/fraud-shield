from __future__ import annotations

import uuid
from contextvars import ContextVar, Token

# Trace id of the request or message being handled right now. Set by the
# HTTP middleware and by the Kafka consumer loop; read by the JSON log
# formatter and by the outbox when it builds an envelope.
_trace_id: ContextVar[str | None] = ContextVar("trace_id", default=None)


def current_trace_id() -> str | None:
    return _trace_id.get()


def bind_trace_id(trace_id: str) -> Token[str | None]:
    return _trace_id.set(trace_id)


def reset_trace_id(token: Token[str | None]) -> None:
    _trace_id.reset(token)


def new_trace_id() -> str:
    return str(uuid.uuid4())
