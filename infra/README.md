# infra/

Infraestructura local de FraudShield. Levanta la base de datos, el broker Kafka y los 5 servicios con un solo comando (n8n queda para más adelante).

## Primera vez

1. Copia el ejemplo de variables y ajusta lo necesario:

   ```powershell
   cp .env.example .env
   ```

2. Levanta la base de datos:

   ```powershell
   docker compose -f infra/docker-compose.yml up -d
   ```

3. Verifica que PostgreSQL está arriba:

   ```powershell
   docker compose -f infra/docker-compose.yml ps
   docker exec -it fraudshield-database psql -U admin -d fraudshield -c "\dn+"
   ```

   Deberías ver los esquemas `tx`, `scoring`, `alerts` y `analytics`.

## Levantar todo (infra + servicios)

El compose también construye y levanta los 5 servicios. El build usa la raíz del repo como contexto porque `shared-contracts` es una dependencia `path`:

```powershell
docker compose -f infra/docker-compose.yml up -d --build
docker compose -f infra/docker-compose.yml ps
```

| Servicio | Contenedor | Puerto host | Docs |
| --- | --- | --- | --- |
| api-gateway | `fraudshield-api-gateway` | 8000 | http://localhost:8000/docs |
| transaction-service | `fraudshield-transaction-service` | 8001 | http://localhost:8001/docs |
| scoring-service | `fraudshield-scoring-service` | 8002 | http://localhost:8002/docs |
| alert-service | `fraudshield-alert-service` | 8003 | http://localhost:8003/docs |
| analytics-service | `fraudshield-analytics-service` | 8004 | http://localhost:8004/docs |

- Cada servicio con base corre `alembic upgrade head` con su propio usuario antes de arrancar `uvicorn`.
- El gateway espera a que los 4 servicios pasen su healthcheck.
- El relay del outbox y los consumidores Kafka vienen encendidos: una transacción registrada viaja sola a scoring, alert y analytics. Un mensaje que falla tras los reintentos queda en `<topic>.dlq`. Para apagarlos, pon el switch en `false` en `infra/.env` (ver `.env.example`).
- Las pruebas end-to-end de ese recorrido viven en `e2e/`.
- `scoring-service` arranca degradado (solo reglas) mientras no haya modelos entrenados.
- Para entrar por el gateway con JWT define `GATEWAY_USERS` en `infra/.env` (entre comillas simples; ver `.env.example`).
- Si el puerto 5432 del host ya está ocupado (p. ej. un PostgreSQL instalado en Windows), cambia `POSTGRES_HOST_PORT`. Los servicios no se ven afectados porque usan `database:5432` dentro de la red docker.
- Para correr solo la infra y los servicios con `uvicorn` local: `docker compose -f infra/docker-compose.yml up -d database broker topics-init`.

## Apagar y limpiar

```powershell
# Apagar sin borrar datos
docker compose -f infra/docker-compose.yml down

# Apagar y borrar todos los datos (vuelve a correr init.sql la próxima vez)
docker compose -f infra/docker-compose.yml down -v
```

## Qué contiene

| Carpeta / archivo | Qué guarda |
| --- | --- |
| `docker-compose.yml` | Stack local (database, broker, topics-init y los 5 servicios; notifier comentado) |
| `.env.example` | Variables de entorno de ejemplo (se versiona) |
| `.env` | Tus variables reales (ignorado por git) |
| `database/postgres/init.sql` | Esquemas y usuarios por servicio |
| `broker/kafka/` | Configuración y topics iniciales (cuando se habilite Kafka) |
| `notifications/n8n/` | Flujos exportados (cuando se habilite n8n) |

## Kafka

El broker arranca con `docker compose up -d`. Un contenedor `topics-init` corre una sola vez al terminar el healthcheck y crea los topics del proyecto (idempotente con `--if-not-exists`):

| Topic | Particiones | DLQ |
| --- | --- | --- |
| `transactions.received.v1` | 6 | `transactions.received.v1.dlq` |
| `transactions.scored.v1`   | 6 | `transactions.scored.v1.dlq` |
| `alerts.raised.v1`         | 3 | `alerts.raised.v1.dlq` |
| `alerts.resolved.v1`       | 3 | `alerts.resolved.v1.dlq` |

Verificar:

```powershell
docker exec -it fraudshield-broker /opt/kafka/bin/kafka-topics.sh --bootstrap-server broker:9092 --list
```

### Cómo apuntar los servicios

- **Desde la red docker** (los servicios del compose ya vienen así): `broker:9092`.
- **Desde tu host** (cuando corras `uvicorn` local): `localhost:29092` (puerto `KAFKA_HOST_PORT`).

Ejemplo de encendido:

```powershell
$env:TRANSACTION_KAFKA_BOOTSTRAP_SERVERS="localhost:29092"
$env:TRANSACTION_OUTBOX_RELAY_ENABLED="true"
poetry run uvicorn transaction.main:app --port 8001
```

Mismo patrón con `SCORING_*`, `ALERT_*` y `ANALYTICS_*` + sus switches `*_CONSUMER_ENABLED`.

## Servicios comentados

Queda `notifier` (n8n) **comentado**; se habilita en la fase de notificaciones.
