from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from analytics.application.internal.commandservices.projection_application_service_impl import (
    ProjectionApplicationServiceImpl,
)
from analytics.application.internal.queryservices.query_application_service_impl import (
    QueryApplicationServiceImpl,
)
from analytics.infrastructure.config.settings import Settings
from analytics.infrastructure.logging import configure as configure_logging
from analytics.infrastructure.messaging.consumers.event_dispatcher_consumer import (
    EventDispatcherConsumer,
)
from analytics.infrastructure.messaging.consumers.kafka_dead_letter_publisher import (
    KafkaDeadLetterPublisher,
)
from analytics.infrastructure.persistence.repositories.analytics_projection_repository_impl import (
    AnalyticsProjectionRepositoryImpl,
)
from analytics.infrastructure.persistence.repositories.analytics_read_repository_impl import (
    AnalyticsReadRepositoryImpl,
)
from analytics.infrastructure.persistence.repositories.processed_event_store_impl import (
    ProcessedEventStoreImpl,
)
from analytics.infrastructure.persistence.session import (
    build_engine,
    build_session_factory,
)
from analytics.interfaces.rest import exception_handlers, metrics, trace_middleware
from analytics.interfaces.rest.analytics_controller import router as analytics_router
from analytics.interfaces.rest.health_controller import router as health_router
from analytics.interfaces.rest.security import api_key


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)

    engine = build_engine(settings.database_url)
    session_factory = build_session_factory(engine)

    projection_service = ProjectionApplicationServiceImpl(
        session_factory=session_factory,
        projection_builder=lambda session: AnalyticsProjectionRepositoryImpl(session),
        store_builder=lambda session: ProcessedEventStoreImpl(session),
    )
    query_service = QueryApplicationServiceImpl(
        session_factory=session_factory,
        read_builder=lambda session: AnalyticsReadRepositoryImpl(session),
    )

    consumer: EventDispatcherConsumer | None = None
    if settings.consumer_enabled:
        consumer = EventDispatcherConsumer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            service=projection_service,
            dead_letters=KafkaDeadLetterPublisher(settings.kafka_bootstrap_servers),
            group_id=settings.consumer_group,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if consumer is not None:
            await consumer.start()
        try:
            yield
        finally:
            if consumer is not None:
                await consumer.stop()
            await engine.dispose()

    app = FastAPI(
        title="Analytics Service",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.projection_application_service = projection_service
    app.state.query_application_service = query_service
    app.state.event_dispatcher_consumer = consumer

    api_key.register(app, settings.api_key_set())
    app.state.messaging_components = [c for c in (consumer,) if c is not None]

    exception_handlers.register(app)
    app.include_router(health_router)
    app.include_router(analytics_router)
    metrics.register(app)
    trace_middleware.register(app)

    return app


app = create_app()
