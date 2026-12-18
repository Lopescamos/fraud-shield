# Pendientes transversales

Tareas que afectan a dos o más servicios, al repositorio o a la infraestructura. Pendientes de un solo servicio viven en `state/estado-<servicio>.md`.

## Pendiente

- [x] Levantar Kafka (KRaft) en `infra/docker-compose.yml`. Resuelto por `feature/infra-kafka`: broker `apache/kafka:3.7.0` single-node con listeners `INTERNAL://broker:9092` y `EXTERNAL://localhost:29092`, auto-create-topics desactivado, volumen `kafka-data` persistente. Un contenedor `topics-init` corre una sola vez y crea los 4 topics + sus `.dlq` con `--if-not-exists`. Los servicios siguen arrancando con sus switches `*_OUTBOX_RELAY_ENABLED` y `*_CONSUMER_ENABLED` en `false`; el usuario los enciende cuando quiera (ver `infra/README.md` para los endpoints exactos).
- [x] Agregar `scoring-service` y `alert-service` al pipeline CI del monorepo. Resuelto por `feature/ci-matrix`: `.github/workflows/ci.yml` corre un job `shared-contracts` (ruff + pytest) y después un job `service` con matrix de los 5 servicios (`transaction-service`, `scoring-service`, `alert-service`, `analytics-service`, `api-gateway`) ejecutando ruff + mypy + lint-imports + pytest; `fail-fast: false`, concurrency por rama con `cancel-in-progress`. El job final `noop`, check obligatorio de `develop` y `main`, solo pasa si pasan todos los demás.
- [ ] Decidir dónde vive la regla `score -> decision` (APPROVE<40, REVIEW 40..89, BLOCK>=90): hoy está en `scoring-service` (como enum de dominio) y duplicada en `alert-service` (`TransactionScoredConsumer._decision_from_score`) y en `analytics-service` (`EventDispatcherConsumer._decision_from_score`). Opciones: promoverla a un campo propio de `TransactionScoredV1` o aceptar el duplicado documentado.
- [ ] Conectar Power BI al endpoint `analytics-service`: configurar el conector Web/JSON con una `ANALYTICS_API_KEYS`, validar los dashboards contra `/analytics/transactions`, `/analytics/alerts`, `/analytics/metrics/daily` y `/analytics/metrics/summary`.
