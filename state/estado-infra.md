# Estado — infra

## Resumen (una línea)
`infra/docker-compose.yml` levanta PostgreSQL 16, Kafka KRaft (con sus topics) y los 5 servicios de FraudShield con un solo `docker compose up -d --build`.

## Último avance
- 2026-12-23: los 5 servicios entran al compose (`feature/infra-services`): build con contexto en la raíz del repo y `.dockerignore` raíz, migraciones Alembic al arrancar, healthchecks `/health` y gateway que espera a los 4 servicios. Variables nuevas documentadas en `infra/.env.example`, uso en `infra/README.md`. Probado en local: los 5 en `healthy` y transacción registrada directo y por el gateway (202, guardada en `tx.transactions`).
- 2026-12-23: healthcheck del broker con `timeout: 15s`; con 5 s se marcaba `unhealthy` mientras se construían las imágenes.
- 2026-12-18: Kafka KRaft (`apache/kafka:3.7.0`) con `topics-init` y logs en el volumen persistente `kafka-data` (`feature/infra-kafka`).
- 2026-11: base del compose con PostgreSQL, `init.sql` (un esquema y un usuario por servicio) y `.env.example` (`feature/infra-base`).

## Pendiente (orden sugerido)
- [ ] Construir las imágenes en el CI (`docker compose -f infra/docker-compose.yml build`) para que los Dockerfiles no se rompan sin que nadie lo note.
- [ ] Habilitar `notifier` (n8n) en la fase de notificaciones.

## Bloqueos / dudas
- ninguno

## Decisiones locales
- 2026-12-23: las migraciones corren en el `CMD` de cada imagen (`alembic upgrade head && exec uvicorn …`) y no en un contenedor aparte; cada servicio migra solo su esquema, así que no compiten entre sí.
- 2026-12-23: los switches `*_OUTBOX_RELAY_ENABLED` y `*_CONSUMER_ENABLED` quedan en `false` en el compose mientras no estén cableados en los `lifespan` (ver `state/pendientes.md`).
