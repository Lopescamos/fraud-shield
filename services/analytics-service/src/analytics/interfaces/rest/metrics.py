from __future__ import annotations

from fastapi import FastAPI
from prometheus_client import CollectorRegistry
from prometheus_client.gc_collector import GCCollector
from prometheus_client.platform_collector import PlatformCollector
from prometheus_client.process_collector import ProcessCollector
from prometheus_fastapi_instrumentator import Instrumentator

from analytics.infrastructure.messaging.consumers.consumer_metrics import (
    ConsumerMetricsCollector,
)

# Probes would drown the real traffic in the latency histograms.
_EXCLUDED = ["/health", "/ready", "/metrics"]


def register(app: FastAPI) -> None:
    """Expose Prometheus metrics (requests, latency, sizes per route) on
    ``GET /metrics``, outside the OpenAPI schema.

    Each app gets its own registry: with the global one, a second app in
    the same process (tests) would silently record nothing.
    """
    registry = CollectorRegistry()
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)
    registry.register(ConsumerMetricsCollector())
    Instrumentator(registry=registry, excluded_handlers=_EXCLUDED).instrument(app).expose(
        app, include_in_schema=False
    )
