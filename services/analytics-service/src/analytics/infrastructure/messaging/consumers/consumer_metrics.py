from __future__ import annotations

from collections.abc import Iterable

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
from prometheus_client.metrics_core import Metric
from prometheus_client.registry import Collector

# The consumer loop records here; each app's /metrics adds this registry
# through ConsumerMetricsCollector (US-27).
CONSUMER_REGISTRY = CollectorRegistry()

MESSAGES = Counter(
    "kafka_consumer_messages",
    "Kafka messages handled, by outcome: processed, retried or dead_lettered.",
    ["group", "topic", "outcome"],
    registry=CONSUMER_REGISTRY,
)
PROCESSING_SECONDS = Histogram(
    "kafka_consumer_processing_seconds",
    "Time to settle a message, retries and DLQ publish included.",
    ["group", "topic"],
    registry=CONSUMER_REGISTRY,
)
LAG = Gauge(
    "kafka_consumer_lag",
    "Messages between the last handled offset and the end of the partition.",
    ["group", "topic", "partition"],
    registry=CONSUMER_REGISTRY,
)


class ConsumerMetricsCollector(Collector):
    """Exposes the consumer metrics through an app's own registry."""

    def collect(self) -> Iterable[Metric]:
        return CONSUMER_REGISTRY.collect()

    def describe(self) -> Iterable[Metric]:
        return []
