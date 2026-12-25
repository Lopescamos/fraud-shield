"""
A transaction posted to the gateway must travel the whole event pipeline:

gateway -> transaction-service -> outbox relay -> transactions.received.v1
-> scoring-service -> outbox relay -> transactions.scored.v1
-> analytics-service (both events projected into one TransactionView)
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx

from tests.conftest import POSTING_API_KEY

PIPELINE_TIMEOUT_S = float(os.getenv("E2E_PIPELINE_TIMEOUT_S", "90"))


def _post_transaction(
    gateway: httpx.Client, *, amount: str, idempotency_key: str, occurred_at: datetime
) -> httpx.Response:
    return gateway.post(
        "/api/v1/transactions",
        headers={"X-API-Key": POSTING_API_KEY, "Idempotency-Key": idempotency_key},
        json={
            "account_id": f"e2e-{uuid.uuid4()}",
            "amount": amount,
            "currency": "PEN",
            "channel": "WEB",
            "occurred_at": occurred_at.isoformat(),
            "device_id": "e2e-device",
        },
    )


def _wait_for_scored_view(analytics: httpx.Client, transaction_id: str, since: datetime) -> dict:
    deadline = time.monotonic() + PIPELINE_TIMEOUT_S
    view: dict | None = None
    while time.monotonic() < deadline:
        response = analytics.get(
            "/analytics/transactions",
            params={"date_from": since.isoformat(), "limit": 1000},
        )
        assert response.status_code == 200, response.text
        view = next((v for v in response.json() if v["transaction_id"] == transaction_id), None)
        if view is not None and view["decision"] is not None:
            return view
        time.sleep(1)
    stage = "never projected" if view is None else "projected but never scored"
    raise AssertionError(f"transaction {transaction_id} {stage} within {PIPELINE_TIMEOUT_S:.0f}s")


def test_transaction_flows_from_gateway_to_analytics(gateway, analytics) -> None:
    occurred_at = datetime.now(UTC).replace(microsecond=0)

    response = _post_transaction(
        gateway, amount="2500.00", idempotency_key=str(uuid.uuid4()), occurred_at=occurred_at
    )

    assert response.status_code == 202, response.text
    transaction_id = response.json()["transaction_id"]
    view = _wait_for_scored_view(analytics, transaction_id, occurred_at - timedelta(seconds=1))
    assert Decimal(view["amount"]) == Decimal("2500.00")
    assert view["channel"] == "WEB"
    assert 0 <= view["risk_score"] <= 100
    assert view["decision"] in {"APPROVE", "REVIEW", "BLOCK"}
    assert view["model_version"]
    assert view["scored_at"] is not None


def test_same_idempotency_key_returns_the_same_transaction(gateway) -> None:
    key = str(uuid.uuid4())
    occurred_at = datetime.now(UTC).replace(microsecond=0)

    first = _post_transaction(gateway, amount="10.00", idempotency_key=key, occurred_at=occurred_at)
    second = _post_transaction(
        gateway, amount="10.00", idempotency_key=key, occurred_at=occurred_at
    )

    assert first.status_code == second.status_code == 202
    assert first.json()["transaction_id"] == second.json()["transaction_id"]


def test_posting_requires_the_api_key(gateway) -> None:
    response = gateway.post("/api/v1/transactions", json={})

    assert response.status_code == 401


def test_summary_counts_projected_transactions(gateway, analytics) -> None:
    occurred_at = datetime.now(UTC).replace(microsecond=0)
    response = _post_transaction(
        gateway, amount="75.50", idempotency_key=str(uuid.uuid4()), occurred_at=occurred_at
    )
    transaction_id = response.json()["transaction_id"]
    _wait_for_scored_view(analytics, transaction_id, occurred_at - timedelta(seconds=1))

    summary = analytics.get("/analytics/metrics/summary")

    assert summary.status_code == 200
    assert summary.json()["total_transactions"] >= 1
