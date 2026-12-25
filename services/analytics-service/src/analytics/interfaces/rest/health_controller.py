from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(tags=["Health"])


@router.get("/health")
async def health() -> dict:
    return {"status": "UP"}


@router.get("/ready")
async def ready(request: Request) -> JSONResponse:
    """503 when the database, or Kafka for an enabled relay/consumer, is
    unreachable. ``checks`` tells which one failed."""
    checks = {"database": await _database_status(request)}
    components = getattr(request.app.state, "messaging_components", [])
    if components:
        connected = all(component.is_connected for component in components)
        checks["kafka"] = "UP" if connected else "DOWN"
    up = all(status == "UP" for status in checks.values())
    return JSONResponse(
        status_code=200 if up else 503,
        content={"status": "UP" if up else "DOWN", "checks": checks},
    )


async def _database_status(request: Request) -> str:
    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        return "DOWN"
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        return "DOWN"
    return "UP"
