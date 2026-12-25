from __future__ import annotations

import os
import time
from collections.abc import Iterator

import httpx
import pytest

GATEWAY_URL = os.getenv("E2E_GATEWAY_URL", "http://localhost:8000")
ANALYTICS_URL = os.getenv("E2E_ANALYTICS_URL", "http://localhost:8004")
POSTING_API_KEY = os.getenv("E2E_POSTING_API_KEY", "dev-posting-key-change-me")
ANALYTICS_API_KEY = os.getenv("E2E_ANALYTICS_API_KEY", "dev-powerbi-key-change-me")
STARTUP_TIMEOUT_S = float(os.getenv("E2E_STARTUP_TIMEOUT_S", "120"))


def _wait_until_ready(client: httpx.Client, name: str) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    last_error = ""
    while time.monotonic() < deadline:
        try:
            response = client.get("/ready")
            if response.status_code == 200:
                return
            last_error = f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            last_error = repr(exc)
        time.sleep(1)
    pytest.fail(f"{name} not ready after {STARTUP_TIMEOUT_S:.0f}s: {last_error}")


@pytest.fixture(scope="session")
def gateway() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=GATEWAY_URL, timeout=10) as client:
        _wait_until_ready(client, "api-gateway")
        yield client


@pytest.fixture(scope="session")
def analytics() -> Iterator[httpx.Client]:
    headers = {"X-API-Key": ANALYTICS_API_KEY}
    with httpx.Client(base_url=ANALYTICS_URL, timeout=10, headers=headers) as client:
        _wait_until_ready(client, "analytics-service")
        yield client
