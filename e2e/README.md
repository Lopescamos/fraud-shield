# e2e/

Pruebas end-to-end contra el stack de `infra/docker-compose.yml`. No importan código de ningún servicio: hablan con el gateway y con analytics por HTTP, como un cliente más.

Qué verifican: una transacción enviada al gateway recorre todo el pipeline de eventos (transaction-service → Kafka → scoring-service → Kafka → analytics-service) y aparece puntuada en `/analytics/transactions`.

## Correrlas

```powershell
docker compose -f infra/docker-compose.yml up -d --build --wait
cd e2e
poetry install --no-root
poetry run pytest -q
```

Variables opcionales: `E2E_GATEWAY_URL`, `E2E_ANALYTICS_URL`, `E2E_POSTING_API_KEY`, `E2E_ANALYTICS_API_KEY`, `E2E_STARTUP_TIMEOUT_S`, `E2E_PIPELINE_TIMEOUT_S`.

En CI corren en el job `e2e`, que además construye las imágenes de los 5 servicios.
